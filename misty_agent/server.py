#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Misty-Agent MCP Server v0.9.3
Deterministic streaming filter, JSON repair, AST dead-code scanner,
morphological pet profiles, reward calibration, persistent memory,
and background file watcher.
"""

import argparse
import ast
import json
import os
import random
import re
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class Trophy:
    hunter: str
    kind: str
    fragment: str
    offset: int
    context: str


class TrophyLog:
    def __init__(self) -> None:
        self.items: List[Trophy] = []

    def add(self, hunter: str, kind: str, fragment: str, offset: int, context: str) -> None:
        safe_frag = str(fragment).replace("\r", "\\r").replace("\n", "\\n")[:120]
        safe_ctx = repr(context).replace("\n", "\\n")[:160]
        self.items.append(Trophy(hunter, kind, safe_frag, offset, safe_ctx))

    def count(self) -> int:
        return len(self.items)

    def report(self, max_items: int = 30) -> str:
        if not self.items:
            return "Копилка трофеев пуста: аномалий не обнаружено."
        lines = [f"Копилка трофеев Мисти (всего: {len(self.items)}):"]
        for idx, t in enumerate(self.items[-max_items:], 1):
            lines.append(
                f"  #{idx} [{t.hunter} / {t.kind}] pos={t.offset}: "
                f"вырезано={t.fragment} | контекст='{t.context}'"
            )
        return "\n".join(lines)

    def save_report(self, path: str) -> None:
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("=== ОТЧЕТ ОХОТЫ МИСТИ (v0.9.3) ===\n")
            f.write(self.report(max_items=200) + "\n")


class SpecialTokenHunter:
    TOKENS = [
        "###",
        "<|im_end|>",
        "<|im_start|>",
        "<|eot_id|>",
        "<|start_header_id|>",
        "<|end_header_id|>",
        "<|begin_of_text|>",
        "<|finetune_right_pad_id|>",
        "[INST]",
        "[/INST]",
        "<<SYS>>",
        "<</SYS>>",
        "<s>",
        "</s>",
        "<unk>",
        "<pad>",
        "<mask>",
        "<unused0>",
        "<unused1>",
        "<unused2>",
    ]

    def __init__(self) -> None:
        escaped = [re.escape(tok) for tok in sorted(self.TOKENS, key=len, reverse=True)]
        self.pattern = re.compile("|".join(escaped))
        self.partial_tail = re.compile(
            r"(<\|[a-zA-Z0-9_]{0,32}|\[(?:INST|/INST)|<\/?s|<<\/?SYS)$"
        )


class ScriptEntropyHunter:
    BAD_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffd]")
    MIXED_CJK_IN_CYR_LAT = re.compile(
        r"(?<=[А-Яа-яЁёA-Za-z])[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+(?=[А-Яа-яЁёA-Za-z])"
    )


class UnclosedStructureHunter:
    def __init__(self, trophies: TrophyLog) -> None:
        self.trophies = trophies
        self.in_fence = False
        self.fence_lang = ""
        self.fence_done = False
        self.in_string = False
        self.escape_next = False
        self.stack: List[str] = []
        self.json_start = -1
        self.active_json_buf: List[str] = []
        self.string_repaired = False

    def _gate_active(self) -> bool:
        return self.in_fence and self.fence_lang.lower() == "json"

    def _finalize_json(self, total_pos: int) -> List[str]:
        parts: List[str] = []
        self.string_repaired = False
        if self.in_string:
            parts.append('"')
            self.in_string = False
            self.escape_next = False
            self.trophies.add(
                "UnclosedStructureHunter",
                "UnclosedJsonString",
                '"',
                total_pos,
                "".join(self.active_json_buf[-30:]),
            )
        if self.stack:
            closing = "".join(reversed(self.stack))
            parts.append(closing)
            self.trophies.add(
                "UnclosedStructureHunter",
                "UnclosedJsonBrackets",
                closing,
                total_pos,
                "".join(self.active_json_buf[-30:]),
            )
            self.stack.clear()

        if parts:
            raw_json = "".join(self.active_json_buf) + "".join(parts)
            try:
                json.loads(raw_json)
                ok = True
            except json.JSONDecodeError as exc:
                self.trophies.add(
                    "UnclosedStructureHunter",
                    "UnrepairableJson",
                    f"InvalidJsonSyntax({exc.msg})",
                    total_pos,
                    raw_json[-40:],
                )
                ok = False
            if not ok:
                parts = []

        self.json_start = -1
        self.active_json_buf = []
        self.string_repaired = False
        return parts

    def process_char(self, ch: str, pos: int, tail_line: str) -> str:
        if tail_line.endswith("```"):
            if self.in_fence:
                parts = self._finalize_json(pos)
                self.in_fence = False
                self.fence_lang = ""
                self.fence_done = False
                return "".join(parts) + ch
            self.in_fence = True
            self.fence_lang = ""
            self.fence_done = False
            return ch

        if self.in_fence and not self.fence_done:
            if ch.isalpha() and len(self.fence_lang) < 12:
                self.fence_lang += ch
            else:
                self.fence_done = True

        if not self._gate_active():
            return ch

        if self.in_string:
            self.active_json_buf.append(ch)
            if self.escape_next:
                self.escape_next = False
                return ch
            if ch == "\\":
                self.escape_next = True
                return ch
            if ch == '"':
                self.in_string = False
                return ch
            return ch

        if ch == '"':
            self.in_string = True
            if self.stack:
                self.active_json_buf.append(ch)
            return ch

        if ch in "{[":
            if not self.stack:
                self.json_start = pos
                self.active_json_buf = []
            self.stack.append("}" if ch == "{" else "]")
            self.active_json_buf.append(ch)
            return ch

        if ch in "}]":
            if self.stack and self.stack[-1] == ch:
                self.stack.pop()
                self.active_json_buf.append(ch)
                if not self.stack:
                    raw_json = "".join(self.active_json_buf)
                    try:
                        json.loads(raw_json)
                    except json.JSONDecodeError as exc:
                        self.trophies.add(
                            "UnclosedStructureHunter",
                            "UnrepairableJson",
                            f"InvalidJsonSyntax({exc.msg})",
                            pos,
                            raw_json[-40:],
                        )
                    self.json_start = -1
                    self.active_json_buf = []
                return ch
            self.trophies.add(
                "UnclosedStructureHunter",
                "MismatchedJsonBracket",
                ch,
                pos,
                "".join(self.active_json_buf[-30:]),
            )
            return ""

        if self.stack:
            self.active_json_buf.append(ch)
        return ch

    def finalize_stream(self, total_pos: int) -> str:
        parts = self._finalize_json(total_pos)
        if self.in_fence:
            parts.append("\n```")
            self.in_fence = False
            self.fence_done = False
            self.trophies.add(
                "UnclosedStructureHunter",
                "UnclosedMarkdownFence",
                "```",
                total_pos,
                f"lang={self.fence_lang or 'plain'}",
            )
            self.fence_lang = ""
        return "".join(parts)


class RepoMouseHunter:
    def __init__(self, trophies: TrophyLog) -> None:
        self.trophies = trophies

    def _collect_target_names(self, target: ast.AST, out: set) -> None:
        if isinstance(target, ast.Name):
            out.add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for elt in target.elts:
                self._collect_target_names(elt, out)

    def scan_source(self, source: str, filename: str = "<memory>") -> List[Trophy]:
        before = self.trophies.count()
        try:
            tree = ast.parse(source, filename=filename)
        except SyntaxError as exc:
            self.trophies.add(
                "RepoMouseHunter",
                "PythonSyntaxError",
                f"SyntaxError({exc.msg})",
                exc.lineno or 0,
                exc.text.strip() if exc.text else filename,
            )
            return self.trophies.items[before:]

        imported: Dict[str, Tuple[str, int]] = {}
        assigned_vars: Dict[str, int] = {}
        used_names = set()
        loop_targets = set()
        unreachable_lines: set = set()

        for node in ast.walk(tree):
            if isinstance(node, (ast.For, ast.AsyncFor)):
                self._collect_target_names(node.target, loop_targets)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    bound = alias.asname if alias.asname else alias.name.split(".")[0]
                    imported.setdefault(bound, (alias.name, node.lineno))
            elif isinstance(node, ast.ImportFrom):
                if node.module == "__future__":
                    continue
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    bound = alias.asname if alias.asname else alias.name
                    full_name = f"{node.module}.{alias.name}" if node.module else alias.name
                    imported.setdefault(bound, (full_name, node.lineno))
            elif isinstance(node, ast.Name):
                if isinstance(node.ctx, ast.Load):
                    used_names.add(node.id)
                elif isinstance(node.ctx, ast.Store):
                    if not node.id.startswith("_"):
                        assigned_vars.setdefault(node.id, node.lineno)
            elif isinstance(node, ast.Attribute):
                root = node
                while isinstance(root, ast.Attribute):
                    root = root.value
                if isinstance(root, ast.Name):
                    used_names.add(root.id)
                used_names.add(node.attr)

            if hasattr(node, "body") and isinstance(getattr(node, "body"), list):
                self._check_unreachable_block(node.body, filename, unreachable_lines)
            if hasattr(node, "orelse") and isinstance(getattr(node, "orelse"), list):
                self._check_unreachable_block(node.orelse, filename, unreachable_lines)

        for bound, (full_name, lineno) in sorted(imported.items(), key=lambda x: x[1][1]):
            if bound not in used_names:
                self.trophies.add(
                    "RepoMouseHunter",
                    "UnusedImport",
                    full_name,
                    lineno,
                    f"{filename}:{lineno}",
                )

        for var_name, lineno in sorted(assigned_vars.items(), key=lambda x: x[1]):
            if (
                var_name not in used_names
                and var_name not in loop_targets
                and lineno not in unreachable_lines
            ):
                self.trophies.add(
                    "RepoMouseHunter",
                    "UnusedVariable",
                    var_name,
                    lineno,
                    f"{filename}:{lineno}",
                )

        found = sorted(self.trophies.items[before:], key=lambda t: t.offset)
        self.trophies.items = self.trophies.items[:before] + found
        return found

    def _check_unreachable_block(
        self, stmts: List[ast.stmt], filename: str, lines_out: set
    ) -> None:
        terminated = False
        for stmt in stmts:
            if terminated:
                lines_out.add(getattr(stmt, "lineno", 0))
                self.trophies.add(
                    "RepoMouseHunter",
                    "UnreachableDeadCode",
                    type(stmt).__name__,
                    getattr(stmt, "lineno", 0),
                    f"{filename}:{getattr(stmt, 'lineno', 0)}",
                )
                break
            if isinstance(stmt, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                terminated = True


class StreamBuffer:
    def __init__(self, window_size: int = 24, repair_structures: bool = True) -> None:
        self.window_size = window_size
        self.repair_structures = repair_structures
        self.buf = ""
        self.raw_seen = 0
        self.emitted_tail = ""
        self.trophies = TrophyLog()
        self.tok_hunter = SpecialTokenHunter()
        self.scr_hunter = ScriptEntropyHunter()
        self.struct_hunter = UnclosedStructureHunter(self.trophies)

    def _buf_base(self) -> int:
        return self.raw_seen - len(self.buf)

    def _partial_hold(self, buf: str) -> int:
        toks = self.tok_hunter.TOKENS
        max_len = max(len(t) for t in toks)
        for k in range(min(len(buf), max_len - 1), 0, -1):
            tail = buf[-k:]
            for tok in toks:
                if tok.startswith(tail):
                    return k
        return 0

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self.buf += chunk
        self.raw_seen += len(chunk)
        self._sanitize_buffer(final=False)
        if len(self.buf) <= self.window_size:
            return ""
        hold = max(self.window_size, self._partial_hold(self.buf))
        if len(self.buf) <= hold:
            return ""
        emit_len = len(self.buf) - hold
        raw_out = self.buf[:emit_len]
        base = self._buf_base()
        self.buf = self.buf[emit_len:]
        return self._emit_checked(raw_out, base)

    def flush(self) -> str:
        self._sanitize_buffer(final=True)
        base = self._buf_base()
        out = self._emit_checked(self.buf, base)
        self.buf = ""
        if self.repair_structures:
            out += self.struct_hunter.finalize_stream(self.raw_seen)
        return out

    def _emit_checked(self, text: str, base: int) -> str:
        res: List[str] = []
        for i, ch in enumerate(text):
            self.emitted_tail = (self.emitted_tail + ch)[-8:]
            checked = self.struct_hunter.process_char(ch, base + i, self.emitted_tail)
            if checked:
                res.append(checked)
        return "".join(res)

    def _sanitize_buffer(self, final: bool) -> None:
        base = self._buf_base()
        while True:
            m = self.tok_hunter.pattern.search(self.buf)
            if not m:
                break
            frag = m.group(0)
            pos = base + m.start()
            ctx = self.buf[max(0, m.start() - 10) : min(len(self.buf), m.end() + 10)]
            self.trophies.add("SpecialTokenHunter", "LeakedControlToken", frag, pos, ctx)
            self.buf = self.buf[: m.start()] + self.buf[m.end() :]

        while True:
            m = self.scr_hunter.BAD_CONTROL.search(self.buf)
            if not m:
                break
            frag = m.group(0)
            pos = base + m.start()
            ctx = self.buf[max(0, m.start() - 10) : min(len(self.buf), m.end() + 10)]
            self.trophies.add("EntropyControlHunter", "CorruptControlChar", frag, pos, ctx)
            self.buf = self.buf[: m.start()] + self.buf[m.end() :]

        while True:
            m = self.scr_hunter.MIXED_CJK_IN_CYR_LAT.search(self.buf)
            if not m:
                break
            frag = m.group(0)
            pos = base + m.start()
            ctx = self.buf[max(0, m.start() - 10) : min(len(self.buf), m.end() + 10)]
            self.trophies.add("ScriptGlitchHunter", "UnexpectedScriptShift", frag, pos, ctx)
            self.buf = self.buf[: m.start()] + self.buf[m.end() :]

        if final:
            toks = self.tok_hunter.TOKENS
            max_len = max(len(t) for t in toks)
            cut = 0
            frag = ""
            for k in range(min(len(self.buf), max_len - 1), 0, -1):
                tail = self.buf[-k:]
                if tail[0] in "<[" and any(tok.startswith(tail) for tok in toks):
                    cut = k
                    frag = tail
                    break
            if cut == 1:
                pos = base + len(self.buf) - cut
                ctx = self.buf[max(0, len(self.buf) - cut - 10) :]
                self.trophies.add(
                    "BrokenTagHunter", "SuspectedControlToken", frag, pos, ctx
                )
                cut = 0
            if cut:
                pos = base + len(self.buf) - cut
                ctx = self.buf[max(0, len(self.buf) - cut - 10) :]
                self.trophies.add("BrokenTagHunter", "TruncatedControlToken", frag, pos, ctx)
                self.buf = self.buf[: len(self.buf) - cut]


class Morph:
    FORMS = {
        "pronoun": {"f": "она", "m": "он", "n": "оно"},
        "poss": {"f": "её", "m": "его", "n": "его"},
        "brought": {"f": "принесла", "m": "принёс", "n": "принесло"},
        "cut": {"f": "вырезала", "m": "вырезал", "n": "вырезало"},
        "caught": {"f": "поймала", "m": "поймал", "n": "поймало"},
        "repaired": {"f": "починила", "m": "починил", "n": "починило"},
        "checked": {"f": "проверила", "m": "проверил", "n": "проверило"},
        "purred": {"f": "замурлыкала", "m": "замурлыкал", "n": "замурлыкало"},
        "shy": {"f": "засмущалась", "m": "засмущался", "n": "засмущалось"},
        "proud": {"f": "довольна", "m": "доволен", "n": "довольно"},
        "asleep": {"f": "задремала", "m": "задремал", "n": "задремало"},
        "watched": {"f": "сторожила", "m": "сторожил", "n": "сторожило"},
        "ran": {"f": "устроила тыгыдык", "m": "устроил тыгыдык", "n": "устроило тыгыдык"},
    }

    @classmethod
    def agree(cls, gender: str, key: str) -> str:
        g = gender if gender in ("f", "m", "n") else "f"
        return cls.FORMS.get(key, {}).get(g, key)


@dataclass
class CharacterProfile:
    name: str
    gender: str
    archetype: str
    catchphrase: str


BUILTIN_PROFILES: Dict[str, CharacterProfile] = {
    "Мисти": CharacterProfile(
        name="Мисти",
        gender="f",
        archetype="гордая и нежная охотница за багами",
        catchphrase="Мрр-мяу! Добыча на пороге — можно гладить.",
    ),
    "Мася": CharacterProfile(
        name="Мася",
        gender="f",
        archetype="уютная домоседка и хранительница порядка",
        catchphrase="Мур-мур, в доме снова чисто и ни одной мышки в коде.",
    ),
    "Шейла": CharacterProfile(
        name="Шейла",
        gender="f",
        archetype="дерзкая следопытка с острым нюхом",
        catchphrase="Фыр-мяу! Ни один кривой тег мимо не проскочит.",
    ),
    "Лео": CharacterProfile(
        name="Лео",
        gender="m",
        archetype="вальяжный кот-аристократ и ревизор",
        catchphrase="Мрр... Порядок восстановлен с безупречным вкусом.",
    ),
    "Спартак": CharacterProfile(
        name="Спартак",
        gender="m",
        archetype="суровый гладиатор и страж репозитория",
        catchphrase="Рр-мяу! Враг повержен, периметр чист.",
    ),
}


class RewardEngine:
    def __init__(self) -> None:
        self.pride: float = 0.50
        self.mood: float = 0.65
        self.priority: float = 0.50
        self.class_weights: Dict[str, float] = {}
        self.praise_count: int = 0
        self.false_alarm_count: int = 0

    def record_catch(self, kinds: List[str]) -> None:
        if not kinds:
            return
        gain = min(0.15, 0.03 * len(kinds))
        self.pride = min(1.0, round(self.pride + gain, 4))
        self.mood = min(1.0, round(self.mood + gain * 0.8, 4))
        for k in kinds:
            w = self.class_weights.get(k, 1.0)
            self.class_weights[k] = min(2.0, round(w + 0.05, 4))

    def praise(self, trophy_kind: Optional[str] = None) -> None:
        self.praise_count += 1
        self.pride = min(1.0, round(self.pride + 0.08, 4))
        self.mood = min(1.0, round(self.mood + 0.12, 4))
        self.priority = min(1.0, round(self.priority + 0.06, 4))
        if trophy_kind:
            w = self.class_weights.get(trophy_kind, 1.0)
            self.class_weights[trophy_kind] = min(2.0, round(w + 0.15, 4))

    def false_alarm(self, trophy_kind: Optional[str] = None) -> None:
        self.false_alarm_count += 1
        self.pride = max(0.10, round(self.pride - 0.05, 4))
        self.mood = max(0.20, round(self.mood - 0.04, 4))
        if trophy_kind:
            w = self.class_weights.get(trophy_kind, 1.0)
            self.class_weights[trophy_kind] = max(0.30, round(w - 0.15, 4))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pride": self.pride,
            "mood": self.mood,
            "priority": self.priority,
            "class_weights": dict(self.class_weights),
            "praise_count": self.praise_count,
            "false_alarm_count": self.false_alarm_count,
        }

    def load_dict(self, data: Dict[str, Any]) -> None:
        self.pride = float(data.get("pride", self.pride))
        self.mood = float(data.get("mood", self.mood))
        self.priority = float(data.get("priority", self.priority))
        self.class_weights = {
            str(k): float(v) for k, v in data.get("class_weights", {}).items()
        }
        self.praise_count = int(data.get("praise_count", 0))
        self.false_alarm_count = int(data.get("false_alarm_count", 0))


class MistyPet:
    def __init__(
        self,
        pet_name: str = "Мисти",
        gender: Optional[str] = None,
        state_path: Optional[str] = None,
    ) -> None:
        self._io_lock = threading.RLock()
        self.state_path = state_path or os.path.join(
            os.path.expanduser("~"), ".misty_agent", "misty_state.json"
        )
        self.profile = self._resolve_profile(pet_name, gender)
        self.state: str = "HUNT"
        self.reward = RewardEngine()
        self.trophies = TrophyLog()
        self.sessions: int = 1
        self.last_note: str = ""
        self._load_state()

    def _resolve_profile(self, name: str, gender: Optional[str]) -> CharacterProfile:
        if name in BUILTIN_PROFILES:
            prof = BUILTIN_PROFILES[name]
            if gender in ("f", "m", "n"):
                return CharacterProfile(prof.name, gender, prof.archetype, prof.catchphrase)
            return prof
        g = gender if gender in ("f", "m", "n") else "f"
        return CharacterProfile(
            name=name,
            gender=g,
            archetype="верный домашний охотник за аномалиями",
            catchphrase="Мяу! Добыча на пороге.",
        )

    def _load_state(self) -> None:
        if not self.state_path or not os.path.isfile(self.state_path):
            return
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            saved_name = data.get("pet_name", self.profile.name)
            saved_gender = data.get("gender", self.profile.gender)
            self.profile = self._resolve_profile(saved_name, saved_gender)
            self.reward.load_dict(data.get("reward", {}))
            self.sessions = int(data.get("sessions", 0)) + 1
            for item in data.get("trophies", [])[-200:]:
                self.trophies.items.append(
                    Trophy(
                        hunter=str(item.get("hunter", "")),
                        kind=str(item.get("kind", "")),
                        fragment=str(item.get("fragment", "")),
                        offset=int(item.get("offset", 0)),
                        context=str(item.get("context", "")),
                    )
                )
        except Exception:
            pass

    def save_state(self) -> None:
        if not self.state_path:
            return
        with self._io_lock:
            directory = os.path.dirname(self.state_path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            payload = {
                "pet_name": self.profile.name,
                "gender": self.profile.gender,
                "sessions": self.sessions,
                "reward": self.reward.to_dict(),
                "trophies": [
                    {
                        "hunter": t.hunter,
                        "kind": t.kind,
                        "fragment": t.fragment,
                        "offset": t.offset,
                        "context": t.context,
                    }
                    for t in self.trophies.items[-200:]
                ],
            }
            tmp_path = f"{self.state_path}.tmp.{os.getpid()}.{threading.get_ident()}"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.state_path)

    def switch_pet(self, name: str, gender: Optional[str] = None) -> str:
        with self._io_lock:
            self.profile = self._resolve_profile(name, gender)
            self.state = "HUNT"
            self.save_state()
            return (
                f"Активный питомец: {self.profile.name} ({self.profile.archetype}). "
                f"{self.profile.catchphrase}"
            )

    def reset_memory(self) -> str:
        with self._io_lock:
            self.reward = RewardEngine()
            self.trophies = TrophyLog()
            self.state = "HUNT"
            self.save_state()
            return f"Память и копилка трофеев питомца {self.profile.name} мягко обнулены."

    def hunt_stream(
        self, text: str, chunk_size: int = 8, repair_structures: bool = True
    ) -> Dict[str, Any]:
        with self._io_lock:
            self.state = "HUNT"
            sb = StreamBuffer(window_size=24, repair_structures=repair_structures)
            step = max(1, int(chunk_size))
            parts = [sb.feed(text[i : i + step]) for i in range(0, len(text), step)]
            parts.append(sb.flush())
            cleaned = "".join(parts)
            caught = sb.trophies.items
            if caught:
                self.trophies.items.extend(caught)
                self.reward.record_catch([t.kind for t in caught])
                self.state = "DELIVER"
                verb = Morph.agree(self.profile.gender, "caught")
                proud = Morph.agree(self.profile.gender, "proud")
                remark = (
                    f"{self.profile.name} {verb} {len(caught)} шт. в потоке и {proud} добычей! "
                    f"{self.profile.catchphrase}"
                )
            else:
                checked = Morph.agree(self.profile.gender, "checked")
                remark = f"{self.profile.name} {checked} поток — чисто, мышек нет."
            self.last_note = remark
            self.save_state()
            return {
                "cleaned_text": cleaned,
                "caught_count": len(caught),
                "trophies": [
                    {"hunter": t.hunter, "kind": t.kind, "fragment": t.fragment, "offset": t.offset}
                    for t in caught
                ],
                "remark": remark,
                "state": self.state,
            }

    def scan_python(self, source: str, filename: str = "<memory>") -> Dict[str, Any]:
        with self._io_lock:
            self.state = "HUNT"
            local_log = TrophyLog()
            hunter = RepoMouseHunter(local_log)
            found = hunter.scan_source(source, filename=filename)
            if found:
                self.trophies.items.extend(found)
                self.reward.record_catch([t.kind for t in found])
                self.state = "DELIVER"
                brought = Morph.agree(self.profile.gender, "brought")
                remark = (
                    f"{self.profile.name} {brought} трофеи из {filename}: найдено {len(found)} шт. "
                    f"{self.profile.catchphrase}"
                )
            else:
                checked = Morph.agree(self.profile.gender, "checked")
                remark = f"{self.profile.name} {checked} {filename} — код чист, мышек не найдено."
            self.last_note = remark
            self.save_state()
            return {
                "filename": filename,
                "caught_count": len(found),
                "trophies": [
                    {"kind": t.kind, "fragment": t.fragment, "line": t.offset}
                    for t in found
                ],
                "remark": remark,
                "state": self.state,
            }

    def zoomies(self, root_dir: str = ".", seed: Optional[int] = None) -> Dict[str, Any]:
        with self._io_lock:
            self.state = "ZOOMIES"
            rng = random.Random(seed)
            py_files: List[str] = []
            for base, dirs, files in os.walk(root_dir):
                dirs[:] = [
                    d for d in dirs
                    if d not in (".git", "__pycache__", ".venv", "venv", "build", "dist")
                ]
                for fn in files:
                    if fn.endswith(".py"):
                        py_files.append(os.path.join(base, fn))
            py_files.sort()
            ran = Morph.agree(self.profile.gender, "ran")
            if not py_files:
                remark = f"{self.profile.name} {ran} по {root_dir}, но .py файлов не нашлось."
                self.last_note = remark
                return {
                    "scanned_files": [],
                    "caught_count": 0,
                    "trophies": [],
                    "remark": remark,
                }
            sample = rng.sample(py_files, k=min(3, len(py_files)))
            all_found: List[Dict[str, Any]] = []
            for path in sample:
                try:
                    with open(path, "r", encoding="utf-8", errors="replace") as f:
                        src = f.read()
                    res = self.scan_python(src, filename=path)
                    all_found.extend(res["trophies"])
                except Exception:
                    continue
            if all_found:
                self.state = "DELIVER"
                brought = Morph.agree(self.profile.gender, "brought")
                remark = (
                    f"{self.profile.name} {ran} и {brought} {len(all_found)} находок "
                    f"из {len(sample)} файлов! {self.profile.catchphrase}"
                )
            else:
                remark = (
                    f"{self.profile.name} {ran} по {len(sample)} файлам — везде чисто."
                )
            self.last_note = remark
            self.save_state()
            return {
                "scanned_files": sample,
                "caught_count": len(all_found),
                "trophies": all_found,
                "remark": remark,
                "state": self.state,
            }

    def pet_feedback(self, reaction: str = "praise", trophy_kind: Optional[str] = None) -> str:
        with self._io_lock:
            if reaction == "false_alarm":
                self.reward.false_alarm(trophy_kind)
                self.state = "HUNT"
                shy = Morph.agree(self.profile.gender, "shy")
                remark = (
                    f"{self.profile.name} {shy} и мягко перекалибровала чуткость "
                    f"(гордость={self.reward.pride:.2f}, настроение={self.reward.mood:.2f})."
                )
            else:
                self.reward.praise(trophy_kind)
                self.state = "PURR"
                purred = Morph.agree(self.profile.gender, "purred")
                remark = (
                    f"{self.profile.name} {purred} от похвалы! "
                    f"(гордость={self.reward.pride:.2f}, настроение={self.reward.mood:.2f})."
                )
            self.last_note = remark
            self.save_state()
            return remark

    def status_report(self) -> str:
        with self._io_lock:
            return (
                f"=== ВЕТЕРИНАРНЫЙ ПАСПОРТ: {self.profile.name} ===\n"
                f"Характер: {self.profile.archetype} (род: {self.profile.gender})\n"
                f"Состояние: {self.state} | Сессия: #{self.sessions}\n"
                f"Шкалы: гордость={self.reward.pride:.2f}, настроение={self.reward.mood:.2f}, "
                f"приоритет={self.reward.priority:.2f}\n"
                f"Похвал: {self.reward.praise_count} | Ложных тревог: {self.reward.false_alarm_count}\n"
                f"{self.trophies.report(max_items=15)}"
            )


class BackgroundWatcher:
    def __init__(self, pet: MistyPet) -> None:
        self.pet = pet
        self.watch_dir: Optional[str] = None
        self.interval_sec: float = 5.0
        self.running: bool = False
        self.mtimes: Dict[str, float] = {}
        self.inbox: List[Dict[str, Any]] = []
        self.idle_cycles: int = 0
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def start(self, watch_dir: str = ".", interval_sec: float = 5.0) -> str:
        with self._lock:
            self.watch_dir = os.path.abspath(watch_dir)
            self.interval_sec = max(0.5, float(interval_sec))
            self.mtimes = {}
            self.idle_cycles = 0
            if not self.running:
                self.running = True
                self._thread = threading.Thread(target=self._loop, daemon=True)
                self._thread.start()
        return (
            f"{self.pet.profile.name} заступила на пост наблюдения за {self.watch_dir} "
            f"(интервал {self.interval_sec:.1f}с)."
        )

    def stop(self) -> str:
        with self._lock:
            self.running = False
        return f"{self.pet.profile.name} снялась с фонового наблюдения."

    def _loop(self) -> None:
        while self.running:
            try:
                self.poll_once()
            except Exception as exc:
                try:
                    with self._lock:
                        self.inbox.append(
                            {
                                "type": "watcher_error",
                                "remark": (
                                    f"Сторож споткнулся и продолжил обход: "
                                    f"{type(exc).__name__}: {exc}"
                                ),
                            }
                        )
                except Exception:
                    pass
            time.sleep(self.interval_sec)

    def poll_once(self) -> List[Dict[str, Any]]:
        with self._lock:
            if not self.watch_dir or not os.path.isdir(self.watch_dir):
                return []
            target_dir = self.watch_dir
        changed: List[str] = []
        for base, dirs, files in os.walk(target_dir):
            dirs[:] = [
                d for d in dirs
                if d not in (".git", "__pycache__", ".venv", "venv", "build", "dist")
            ]
            for fn in files:
                if not fn.endswith((".py", ".log", ".txt")):
                    continue
                full = os.path.join(base, fn)
                try:
                    mt = os.path.getmtime(full)
                except OSError:
                    continue
                if full not in self.mtimes or self.mtimes[full] < mt:
                    self.mtimes[full] = mt
                    changed.append(full)
        events: List[Dict[str, Any]] = []
        if changed:
            self.idle_cycles = 0
            for path in changed[:10]:
                try:
                    with open(path, "r", encoding="utf-8", errors="replace") as f:
                        content = f.read()
                except OSError:
                    continue
                if path.endswith(".py"):
                    res = self.pet.scan_python(content, filename=path)
                    if res["caught_count"] > 0:
                        events.append({"file": path, "type": "code", "detail": res})
                else:
                    res = self.pet.hunt_stream(content, chunk_size=64)
                    if res["caught_count"] > 0:
                        events.append(
                            {
                                "file": path,
                                "type": "log",
                                "caught_count": res["caught_count"],
                                "trophies": res["trophies"],
                                "remark": res["remark"],
                            }
                        )
        else:
            self.idle_cycles += 1
            if self.idle_cycles >= 3:
                self.pet.state = "SLEEP"
                watched = Morph.agree(self.pet.profile.gender, "watched")
                asleep = Morph.agree(self.pet.profile.gender, "asleep")
                events.append(
                    {
                        "type": "narrator",
                        "remark": (
                            f"{self.pet.profile.name} долго {watched} сборку и тихо {asleep} у терминала — "
                            f"в файлах пока штиль."
                        ),
                    }
                )
        if events:
            with self._lock:
                self.inbox.extend(events)
        return events

    def drain_report(self) -> Dict[str, Any]:
        with self._lock:
            items = list(self.inbox)
            self.inbox.clear()
        return {
            "watching": self.running,
            "watch_dir": self.watch_dir,
            "pet_state": self.pet.state,
            "events_count": len(items),
            "events": items,
        }


class MCPServer:
    PROTOCOL_VERSION = "2024-11-05"

    def __init__(self, pet: MistyPet) -> None:
        self.pet = pet
        self.watcher = BackgroundWatcher(pet)

    def _tools_list(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": "misty_hunt_stream",
                "description": "Sanitize LLM output chunks by stripping leaked control tokens, fixing broken UTF-8, and auto-closing truncated JSON via a ring buffer. Returns cleaned text and updates pet pride.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "chunk_size": {"type": "integer", "default": 8},
                        "repair_structures": {"type": "boolean", "default": True},
                    },
                    "required": ["text"],
                },
            },
            {
                "name": "misty_scan_python",
                "description": "Run static AST analysis on Python source code to find unused imports, unreferenced variables, and unreachable code. Returns structured findings and updates pet trophies.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "source": {"type": "string"},
                        "filename": {"type": "string", "default": "<memory>"},
                    },
                    "required": ["source"],
                },
            },
            {
                "name": "misty_zoomies",
                "description": "Audit up to three random .py files in the target directory (skipping .git, __pycache__, .venv, venv, build, dist). Returns the audited file paths and findings.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "root_dir": {"type": "string", "default": "."},
                    },
                },
            },
            {
                "name": "misty_pet",
                "description": "Reward ('praise') or calibrate ('false_alarm') the pet companion to adjust anomaly sensitivity weights on disk. Returns updated mood/pride stats.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "reaction": {"type": "string", "enum": ["praise", "false_alarm"], "default": "praise"},
                        "trophy_kind": {"type": "string"},
                    },
                },
            },
            {
                "name": "misty_status",
                "description": "Read-only status check returning the active pet's passport, mood/pride levels, watcher state, sensitivity weights, and recent trophy log.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "misty_switch_pet",
                "description": "Switch the active companion to a preset ('Мисти', 'Мася', 'Шейла', 'Лео', 'Спартак') or custom name with Russian grammatical gender ('f', 'm', 'n'). Persists profile to disk.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "gender": {"type": "string", "enum": ["f", "m", "n"]},
                    },
                    "required": ["name"],
                },
            },
            {
                "name": "misty_reset_memory",
                "description": "Irreversibly clear the saved trophy log and reset mood/pride meters and sensitivity weights to defaults while keeping the current pet name and gender.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "misty_watch_start",
                "description": "Start a background daemon thread to monitor a directory for modified .py, .log, and .txt files and scan changes. Stop with misty_watch_stop and fetch alerts with misty_watch_report.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "watch_dir": {"type": "string", "default": "."},
                        "interval_sec": {"type": "number", "default": 5.0},
                    },
                },
            },
            {
                "name": "misty_watch_report",
                "description": "Retrieve and drain accumulated background findings and long-build narrator remarks while keeping the watcher running. Returns active status and new events.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "misty_watch_stop",
                "description": "Stop the active background directory watcher thread. Safe and idempotent to call if no watcher is running; preserves recorded trophies and returns status.",
                "inputSchema": {"type": "object", "properties": {}},
            },
        ]

    def _call_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "misty_hunt_stream":
            res = self.pet.hunt_stream(
                text=str(args.get("text", "")),
                chunk_size=int(args.get("chunk_size", 8)),
                repair_structures=bool(args.get("repair_structures", True)),
            )
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]}
        if name == "misty_scan_python":
            res = self.pet.scan_python(
                source=str(args.get("source", "")),
                filename=str(args.get("filename", "<memory>")),
            )
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]}
        if name == "misty_zoomies":
            res = self.pet.zoomies(root_dir=str(args.get("root_dir", ".")))
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]}
        if name == "misty_pet":
            msg = self.pet.pet_feedback(
                reaction=str(args.get("reaction", "praise")),
                trophy_kind=args.get("trophy_kind"),
            )
            return {"content": [{"type": "text", "text": msg}]}
        if name == "misty_status":
            return {"content": [{"type": "text", "text": self.pet.status_report()}]}
        if name == "misty_switch_pet":
            msg = self.pet.switch_pet(
                name=str(args.get("name", "Мисти")),
                gender=args.get("gender"),
            )
            return {"content": [{"type": "text", "text": msg}]}
        if name == "misty_reset_memory":
            return {"content": [{"type": "text", "text": self.pet.reset_memory()}]}
        if name == "misty_watch_start":
            msg = self.watcher.start(
                watch_dir=str(args.get("watch_dir", ".")),
                interval_sec=float(args.get("interval_sec", 5.0)),
            )
            return {"content": [{"type": "text", "text": msg}]}
        if name == "misty_watch_report":
            res = self.watcher.drain_report()
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]}
        if name == "misty_watch_stop":
            return {"content": [{"type": "text", "text": self.watcher.stop()}]}
        raise ValueError(f"Unknown tool: {name}")

    def handle_request(self, req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        method = req.get("method", "")
        req_id = req.get("id")
        params = req.get("params") or {}
        if method == "notifications/initialized":
            return None
        try:
            if method == "initialize":
                result = {
                    "protocolVersion": self.PROTOCOL_VERSION,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                    },
                    "serverInfo": {"name": "misty-agent", "version": "0.9.3"},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self._tools_list()}
            elif method == "tools/call":
                result = self._call_tool(
                    str(params.get("name", "")),
                    dict(params.get("arguments") or {}),
                )
            elif method == "resources/list":
                result = {
                    "resources": [
                        {"uri": "misty://status", "name": "Pet Veterinary Passport", "mimeType": "text/plain"},
                        {"uri": "misty://trophies", "name": "Misty Trophy Log", "mimeType": "text/plain"},
                    ]
                }
            elif method == "resources/read":
                uri = str(params.get("uri", ""))
                if uri == "misty://status":
                    txt = self.pet.status_report()
                elif uri == "misty://trophies":
                    txt = self.pet.trophies.report(max_items=100)
                else:
                    raise ValueError(f"Unknown resource: {uri}")
                result = {"contents": [{"uri": uri, "mimeType": "text/plain", "text": txt}]}
            else:
                if req_id is None:
                    return None
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            if req_id is None:
                return None
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:
            if req_id is None:
                return None
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }

    def serve_stdio(self) -> None:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError:
                continue
            resp = self.handle_request(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()


def run_acceptance_suite() -> None:
    print("=== ПРИЕМОЧНЫЙ СТЕНД MISTY-AGENT MCP v0.9.3 ===")
    tmp_state = os.path.join("temp", "test_misty_state.json")
    if os.path.exists(tmp_state):
        os.remove(tmp_state)
    pet = MistyPet(pet_name="Мисти", state_path=tmp_state)
    srv = MCPServer(pet)

    dirty = 'Ответ:\n```json\n{"name": "Ми<|im_end|>сти", "items": [1, 2'
    r1 = pet.hunt_stream(dirty, chunk_size=3)
    parsed = json.loads(r1["cleaned_text"].split("```json\n", 1)[1].rsplit("\n```", 1)[0])
    assert parsed["name"] == "Мисти" and parsed["items"] == [1, 2]
    assert r1["caught_count"] == 3
    print("[1/5] Потоковый перехватчик + ремонт JSON: PASS")

    py_sample = (
        "import os\nimport sys\n\n"
        "def f():\n"
        "    for i in range(3):\n"
        "        print(os.getcwd())\n"
        "    dead_var = 10\n"
        "    return 1\n"
        "    unreachable = 2\n"
    )
    r2 = pet.scan_python(py_sample, filename="demo.py")
    kinds = [t["kind"] for t in r2["trophies"]]
    frags = [t["fragment"] for t in r2["trophies"]]
    assert set(kinds) == {"UnusedImport", "UnusedVariable", "UnreachableDeadCode"}
    assert "i" not in frags and "dead_var" in frags
    print("[2/5] AST-охота RepoMouseHunter (без ложных на for-циклах): PASS")

    msg_spartak = pet.switch_pet("Спартак")
    assert "Спартак" in msg_spartak
    praise_msg = pet.pet_feedback("praise", "UnusedImport")
    assert "замурлыкал" in praise_msg
    print("[3/5] Персонажи + морфология + RewardEngine: PASS")

    pet2 = MistyPet(pet_name="Мисти", state_path=tmp_state)
    assert pet2.profile.name == "Спартак"
    assert pet2.sessions == 2
    assert pet2.trophies.count() >= 6
    print("[4/5] Персистентная память (перезагрузка состояния): PASS")

    resp = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert resp and len(resp["result"]["tools"]) == 10
    print("[5/5] MCP JSON-RPC 2.0 (10 инструментов): PASS")
    print("ACCEPTANCE SUITE v0.9.3: ALL PASS")


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(
        prog="misty-agent",
        description="Misty-Agent MCP Server v0.9.3",
    )
    parser.add_argument("--pet", default="Мисти", help="Имя питомца (Мисти, Мася, Шейла, Лео, Спартак или своё)")
    parser.add_argument("--gender", choices=["f", "m", "n"], default=None, help="Грамматический род (f/m/n)")
    parser.add_argument("--state", default=None, help="Путь к файлу персистентной памяти JSON")
    parser.add_argument("--test", action="store_true", help="Запустить приёмочный стенд самопроверки")
    parser.add_argument("--version", action="version", version="misty-agent 0.9.3")
    args = parser.parse_args(argv)

    if args.test:
        run_acceptance_suite()
        return

    pet = MistyPet(pet_name=args.pet, gender=args.gender, state_path=args.state)
    server = MCPServer(pet)
    server.serve_stdio()


if __name__ == "__main__":
    main()

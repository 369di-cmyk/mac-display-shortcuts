#!/usr/bin/env python3
"""Universal, zero-config macOS multi-display toggle & layout restoration controller.

Features:
- Works out of the box with 2, 3, 4, or more displays (built-in + external, or all external).
- Automatically learns and updates display hardware identities & layout (resolution, refresh rate,
  HiDPI scaling, color depth, position, rotation) when monitors are added, replaced, or rearranged.
- Never trusts stale numeric CGDirectDisplayIDs without verifying hardware identity (vendor/model/serial).
- Never disables the active main display; idempotent on repeated disable/restore calls.
- Atomic state persistence (mkstemp + fsync + os.replace) and file locking against concurrent runs.
- Pure native CoreGraphics/SkyLight/MonitorPanel layout restoration (zero mandatory third-party tools),
  with optional displayplacer fallback if installed.
"""

from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any


PROFILE_VERSION = 3
STATE_VERSION = 3


class Failure(Exception):
    """User-facing operational or safety verification error."""


def fingerprint(d: dict[str, Any]) -> tuple[int, int, int]:
    return (int(d["vendor"]), int(d["model"]), int(d["serial"]))


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_str = tempfile.mkstemp(prefix=f"{path.name}.", dir=path.parent)
    tmp_path = Path(tmp_str)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def display_to_profile_entry(d: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": str(d.get("name") or f"Display {d['id']}"),
        "uuid": str(d.get("uuid") or ""),
        "vendor": int(d["vendor"]),
        "model": int(d["model"]),
        "serial": int(d["serial"]),
        "builtin": bool(d.get("builtin", False)),
        "main": bool(d["main"]),
        "width": int(d["width"]),
        "height": int(d["height"]),
        "hz": int(d.get("hz", 0)),
        "depth": int(d.get("depth", 0)),
        "scaling": bool(d.get("scaling", True)),
        "x": int(d["x"]),
        "y": int(d["y"]),
        "rotation": int(d.get("rotation", 0)),
    }


def load_profile(base: Path) -> list[dict[str, Any]] | None:
    path = base / "profile.json"
    if not path.exists() or path.stat().st_size == 0:
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        version = raw.get("version")
        displays = raw.get("displays")
        if version not in (2, PROFILE_VERSION) or not isinstance(displays, list) or not displays:
            raise ValueError("unsupported profile schema")
        normalized: list[dict[str, Any]] = []
        main_count = 0
        for item in displays:
            entry = {
                "name": str(item.get("name") or "Display"),
                "uuid": str(item.get("uuid") or ""),
                "vendor": int(item["vendor"]),
                "model": int(item["model"]),
                "serial": int(item["serial"]),
                "builtin": bool(item.get("builtin", False)),
                "main": bool(item["main"]),
                "width": int(item["width"]),
                "height": int(item["height"]),
                "hz": int(item.get("hz", 0)),
                "depth": int(item.get("depth", 0)),
                "scaling": bool(item.get("scaling", True)),
                "x": int(item["x"]),
                "y": int(item["y"]),
                "rotation": int(item.get("rotation", 0)),
            }
            if entry["width"] <= 0 or entry["height"] <= 0:
                raise ValueError("invalid profile dimensions")
            if entry["main"]:
                main_count += 1
            normalized.append(entry)
        if main_count != 1:
            raise ValueError("profile must have exactly one main display")
        return normalized
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Failure(f"配置文件格式错误，已保留原文件且未切换显示器：{path} ({e})") from e


def save_profile(base: Path, entries: list[dict[str, Any]]) -> None:
    payload = {
        "version": PROFILE_VERSION,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "displays": entries,
    }
    atomic_write_json(base / "profile.json", payload)


def _state_file_candidates(base: Path) -> list[Path]:
    return [base / "disabled_state.json", base / "disabled_ids"]


def load_state(base: Path) -> dict[str, Any] | None:
    for path in _state_file_candidates(base):
        if not path.exists() or path.stat().st_size == 0:
            continue
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if state.get("version") not in (2, STATE_VERSION) or not isinstance(state.get("displays"), list):
                raise ValueError("unsupported state format")
            for d in state["displays"]:
                if (
                    type(d.get("id")) is not int
                    or d["id"] <= 0
                    or not isinstance(d.get("uuid", ""), str)
                ):
                    raise ValueError("invalid state entry")
                fingerprint(d)
            return state
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise Failure(f"恢复记录格式错误，已保留原文件且未切换显示器：{path} ({e})") from e
    return None


def save_state(base: Path, secondaries: list[dict[str, Any]]) -> None:
    payload = {
        "version": STATE_VERSION,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "displays": [
            {
                "id": int(d["id"]),
                "name": str(d.get("name") or f"Display {d['id']}"),
                "uuid": str(d.get("uuid") or ""),
                "vendor": int(d["vendor"]),
                "model": int(d["model"]),
                "serial": int(d["serial"]),
            }
            for d in secondaries
        ],
    }
    atomic_write_json(base / "disabled_state.json", payload)


def collect_probe_candidates(
    profile: list[dict[str, Any]] | None, state: dict[str, Any] | None
) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()
    if profile:
        for p in profile:
            u = str(p.get("uuid") or "").strip()
            if u and u not in seen:
                seen.add(u)
                candidates.append(u)
    if state:
        for d in state.get("displays", []):
            for val in (str(d.get("id") or ""), str(d.get("uuid") or "").strip()):
                if val and val not in seen:
                    seen.add(val)
                    candidates.append(val)
    return candidates


def match_inventory_to_profile(
    profile: list[dict[str, Any]], inventory: list[dict[str, Any]]
) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Match profile targets to live inventory entries.

    Returns:
      matched: {profile_index: inventory_entry}
      missing_profile: list of unmatched profile entries
      extra_inventory: list of unmatched inventory entries
    """
    matched: dict[int, dict[str, Any]] = {}
    used_inv_ids: set[int] = set()

    # Pass 1: Exact non-empty UUID match.
    for idx, p in enumerate(profile):
        p_uuid = p.get("uuid") or ""
        if not p_uuid:
            continue
        uuid_hits = [
            d
            for d in inventory
            if d["id"] not in used_inv_ids
            and (d.get("uuid") or "") == p_uuid
            and fingerprint(d) == fingerprint(p)
        ]
        if len(uuid_hits) == 1:
            matched[idx] = uuid_hits[0]
            used_inv_ids.add(uuid_hits[0]["id"])

    # Pass 2: Hardware fingerprint (vendor, model, serial) match.
    # Supports unique port moves (UUID changed on new port) and identical unserialized monitors.
    unmatched_indices = [idx for idx in range(len(profile)) if idx not in matched]
    by_fp: dict[tuple[int, int, int], list[int]] = {}
    for idx in unmatched_indices:
        by_fp.setdefault(fingerprint(profile[idx]), []).append(idx)

    for fp, p_indices in by_fp.items():
        candidates = sorted(
            [d for d in inventory if d["id"] not in used_inv_ids and fingerprint(d) == fp],
            key=lambda d: (not bool(d.get("main")), int(d["id"])),
        )
        # Align main display flag first when pairing.
        remaining_candidates = list(candidates)
        for idx in p_indices:
            want_main = bool(profile[idx]["main"])
            pick = next(
                (d for d in remaining_candidates if bool(d.get("main")) == want_main),
                None,
            )
            if pick is None and not want_main and remaining_candidates:
                # Only pair non-main profile entries with non-main candidates.
                pick = next((d for d in remaining_candidates if not bool(d.get("main"))), None)
            if pick is not None:
                matched[idx] = pick
                used_inv_ids.add(pick["id"])
                remaining_candidates.remove(pick)

    missing_profile = [profile[idx] for idx in range(len(profile)) if idx not in matched]
    extra_inventory = [d for d in inventory if d["id"] not in used_inv_ids]
    return matched, missing_profile, extra_inventory


def single_layout_matches(p: dict[str, Any], d: dict[str, Any]) -> bool:
    if not d.get("online") or not d.get("active"):
        return False
    for key in ("width", "height", "x", "y", "rotation"):
        if int(d[key]) != int(p[key]):
            return False
    if "scaling" in p and "scaling" in d:
        if bool(d["scaling"]) != bool(p["scaling"]):
            return False
    p_hz = int(p.get("hz", 0))
    d_hz = int(d.get("hz", 0))
    if p_hz > 0 and d_hz > 0 and abs(d_hz - p_hz) > 1:
        return False
    return True


def all_layouts_match(profile: list[dict[str, Any]], matched: dict[int, dict[str, Any]]) -> bool:
    if len(matched) != len(profile):
        return False
    return all(single_layout_matches(profile[idx], matched[idx]) for idx in range(len(profile)))


class NativeBackend:
    def __init__(self, base: Path):
        self.helper = base / "display_mode_helper"
        self.placer = self._find_displayplacer()

    @staticmethod
    def _find_displayplacer() -> Path | None:
        found = shutil.which("displayplacer")
        if found:
            return Path(found)
        for candidate in ("/opt/homebrew/bin/displayplacer", "/usr/local/bin/displayplacer"):
            p = Path(candidate)
            if p.is_file() and os.access(p, os.X_OK):
                return p
        return None

    def call(self, argv: list[Any], timeout: int = 30) -> str:
        try:
            r = subprocess.run(
                [str(x) for x in argv],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Failure(f"组件执行失败：{e}") from e
        if r.returncode != 0:
            detail = r.stderr.strip() or r.stdout.strip()
            raise Failure(f"组件返回错误 {r.returncode}：{detail}")
        return r.stdout

    def inventory(self, candidates: list[str] | None = None) -> list[dict[str, Any]]:
        cmd: list[Any] = [self.helper, "list"]
        if candidates:
            cmd.extend(candidates)
        try:
            return json.loads(self.call(cmd))
        except ValueError as e:
            raise Failure(f"显示器枚举无效：{e}") from e

    def configure(self, enable: bool, targets: list[dict[str, Any]]) -> None:
        args = [f"{d['id']}:{d['vendor']}:{d['model']}:{d['serial']}" for d in targets]
        if not args:
            return
        action = "enable" if enable else "disable"
        self.call([self.helper, action] + args)

    def layout(self, pairs: list[tuple[dict[str, Any], dict[str, Any]]]) -> None:
        """Apply layout to [(profile_entry, live_inventory_entry), ...] natively."""
        specs = [
            (
                f"{d['id']}:{d['vendor']}:{d['model']}:{d['serial']}:"
                f"{p['width']}:{p['height']}:{int(p.get('hz', 0))}:{int(p.get('depth', 0))}:"
                f"{1 if p.get('scaling', True) else 0}:{p['x']}:{p['y']}:{p['rotation']}"
            )
            for p, d in pairs
        ]
        if not specs:
            return
        try:
            self.call([self.helper, "layout"] + specs)
        except Failure:
            # Optional fallback to displayplacer if installed and all UUIDs are available.
            if self.placer and all(d.get("uuid") or p.get("uuid") for p, d in pairs):
                dp_args = []
                for p, d in pairs:
                    uid = d.get("uuid") or p["uuid"]
                    parts = [f"id:{uid}", f"res:{p['width']}x{p['height']}"]
                    if int(p.get("hz", 0)) > 0:
                        parts.append(f"hz:{int(p['hz'])}")
                    if int(p.get("depth", 0)) > 0:
                        parts.append(f"color_depth:{int(p['depth'])}")
                    parts.append("enabled:true")
                    parts.append(f"scaling:{'on' if p.get('scaling', True) else 'off'}")
                    parts.append(f"origin:({p['x']},{p['y']})")
                    parts.append(f"degree:{p['rotation']}")
                    dp_args.append(" ".join(parts))
                self.call([self.placer] + dp_args)
            else:
                raise


def ensure_main_online(inventory: list[dict[str, Any]]) -> dict[str, Any]:
    mains = [d for d in inventory if d.get("main") and d.get("online")]
    if len(mains) != 1:
        raise Failure("未检测到唯一在线主屏；为保护主屏可用，已停止操作。")
    return mains[0]


def build_updated_profile_for_disable(
    inventory: list[dict[str, Any]],
    existing_profile: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Build an up-to-date multi-display profile right before disabling online secondaries.

    - Captures fresh live mode/position/refresh-rate for all currently online displays.
    - Preserves any currently connected *offline* secondary display from existing_profile
      (so partial disable states never lose an already-disabled third display).
    - Automatically drops monitors that were physically disconnected/replaced.
    """
    online_displays = [d for d in inventory if d.get("online")]
    offline_displays = [d for d in inventory if not d.get("online") and not d.get("main")]

    entries = [display_to_profile_entry(d) for d in online_displays]

    if existing_profile and offline_displays:
        for off_d in offline_displays:
            prior = next(
                (
                    p
                    for p in existing_profile
                    if not p["main"] and fingerprint(p) == fingerprint(off_d)
                ),
                None,
            )
            if prior is not None:
                entries.append(dict(prior))

    # Sort deterministically: main display first, then by (x, y, vendor, model, serial).
    entries.sort(key=lambda e: (not e["main"], e["x"], e["y"], e["vendor"], e["model"], e["serial"]))
    return entries


def wait_until_targets_state(
    backend: NativeBackend,
    targets: list[dict[str, Any]],
    want_online: bool,
    candidates: list[str],
    timeout: float = 20.0,
) -> list[dict[str, Any]]:
    target_fps = [fingerprint(t) for t in targets]
    deadline = time.monotonic() + timeout
    last_waiting = ""

    while True:
        inv = backend.inventory(candidates)
        non_main = [d for d in inv if not d.get("main")]
        pending: list[str] = []
        remaining = list(non_main)
        for t, fp in zip(targets, target_fps):
            hit = next(
                (
                    d
                    for d in remaining
                    if fingerprint(d) == fp
                    and bool(d.get("online")) == want_online
                    and (not want_online or bool(d.get("active")))
                ),
                None,
            )
            if hit is not None:
                remaining.remove(hit)
            else:
                pending.append(str(t.get("name") or f"ID {t['id']}"))

        if not pending:
            return inv

        last_waiting = "、".join(pending)
        if time.monotonic() >= deadline:
            state_word = "上线" if want_online else "停用"
            raise Failure(
                f"等待显示器{state_word}超时：{last_waiting}。恢复记录已保留；未继续变更布局。"
            )
        time.sleep(0.5 if timeout > 0 else 0)


def enable_with_1001_isolation(backend: NativeBackend, offline_targets: list[dict[str, Any]]) -> None:
    """Enable offline secondary displays; isolate offending panel if batch commit returns 1001."""
    try:
        backend.configure(True, offline_targets)
    except Failure as e:
        if "Commit display configuration failed: 1001" not in str(e):
            raise
        if len(offline_targets) > 1:
            failed: list[str] = []
            for target in offline_targets:
                try:
                    backend.configure(True, [target])
                except Failure as sub_err:
                    label = target.get("name") or f"ID {target['id']}"
                    failed.append(f"{label} ({sub_err})")
            if not failed:
                return
            detail = "；".join(failed)
        else:
            detail = str(e)
        try:
            snapshot = json.dumps(backend.inventory(), ensure_ascii=False)
        except Failure as diag_err:
            snapshot = f"枚举失败：{diag_err}"
        raise Failure(
            f"macOS 拒绝了副屏启用请求（{detail}）；旧恢复记录已保留。\n"
            f"请检查该副屏的电源、输入源或信号线（切勿拔动主屏）。\n"
            f"当前显示器状态：{snapshot}"
        ) from e


def run_save(base: Path, backend: NativeBackend) -> str:
    existing_profile = load_profile(base)
    existing_state = load_state(base)
    candidates = collect_probe_candidates(existing_profile, existing_state)
    inv = backend.inventory(candidates)
    ensure_main_online(inv)
    online = [d for d in inv if d.get("online") and d.get("active")]
    if len(online) < 2:
        raise Failure("当前仅 1 台显示器在线；请先开启所有需要保存的副屏后再执行 save。")
    entries = [display_to_profile_entry(d) for d in online]
    entries.sort(key=lambda e: (not e["main"], e["x"], e["y"], e["vendor"], e["model"], e["serial"]))
    secondaries = [d for d in online if not d.get("main")]
    save_profile(base, entries)
    save_state(base, secondaries)
    names = "、".join(e["name"] for e in entries)
    return f"已保存当前 {len(entries)} 台显示器布局配置（{names}）。"


def run_status(base: Path, backend: NativeBackend, as_json: bool = False) -> str:
    existing_profile = load_profile(base)
    existing_state = load_state(base)
    candidates = collect_probe_candidates(existing_profile, existing_state)
    inv = backend.inventory(candidates)
    if as_json:
        return json.dumps(
            {"inventory": inv, "profile": existing_profile, "state": existing_state},
            ensure_ascii=False,
            indent=2,
        )
    lines = [f"当前枚举到 {len(inv)} 台显示器："]
    for d in inv:
        role = "主屏" if d.get("main") else "副屏"
        status = "在线" if d.get("online") else "已关闭(离线)"
        hz_part = f" @ {d['hz']}Hz" if d.get("hz") else ""
        scale_part = " HiDPI" if d.get("scaling") else ""
        lines.append(
            f"  - [{role}/{status}] {d.get('name')} (ID={d['id']}, "
            f"{d['vendor']}:{d['model']}:{d['serial']}): "
            f"{d['width']}x{d['height']}{hz_part}{scale_part} origin=({d['x']},{d['y']}) rot={d['rotation']}"
        )
    if existing_profile:
        saved_names = "、".join(p["name"] for p in existing_profile)
        lines.append(f"已保存配置（共 {len(existing_profile)} 台）：{saved_names}")
    else:
        lines.append("已保存配置：尚未生成（首次执行仅主屏或恢复时将自动保存）")
    return "\n".join(lines)


def run_disable(base: Path, backend: NativeBackend, timeout: float = 20.0) -> str:
    existing_profile = load_profile(base)
    existing_state = load_state(base)
    candidates = collect_probe_candidates(existing_profile, existing_state)
    inv = backend.inventory(candidates)
    ensure_main_online(inv)

    online_secondaries = [d for d in inv if not d.get("main") and d.get("online")]
    offline_secondaries = [d for d in inv if not d.get("main") and not d.get("online")]

    if not online_secondaries:
        if not offline_secondaries and not existing_profile:
            return "当前仅检测到 1 台主显示器在线，无需切换。"
        return "当前已仅主屏；未修改恢复记录，也未切换显示器。"

    updated_profile = build_updated_profile_for_disable(inv, existing_profile)
    all_connected_secondaries = online_secondaries + offline_secondaries

    # Persist updated profile and recovery state atomically BEFORE disabling displays.
    save_profile(base, updated_profile)
    save_state(base, all_connected_secondaries)

    backend.configure(False, online_secondaries)
    wait_until_targets_state(backend, online_secondaries, False, candidates, timeout=timeout)
    return f"已关闭 {len(online_secondaries)} 台副屏（共 {len(updated_profile)} 台显示器配置已自动保存）。"


def run_restore(base: Path, backend: NativeBackend, timeout: float = 20.0) -> str:
    existing_profile = load_profile(base)
    existing_state = load_state(base)
    candidates = collect_probe_candidates(existing_profile, existing_state)
    inv = backend.inventory(candidates)
    ensure_main_online(inv)

    # First-run bootstrap when no profile.json exists yet.
    if existing_profile is None:
        offline_secondaries = [d for d in inv if not d.get("main") and not d.get("online")]
        if offline_secondaries:
            enable_with_1001_isolation(backend, offline_secondaries)
            inv = wait_until_targets_state(backend, offline_secondaries, True, candidates, timeout=timeout)
        online = [d for d in inv if d.get("online") and d.get("active")]
        if len(online) < 2:
            raise Failure("未检测到任何副屏，且尚无已保存的多显示器配置。请检查副屏连接。")
        entries = [display_to_profile_entry(d) for d in online]
        entries.sort(key=lambda e: (not e["main"], e["x"], e["y"], e["vendor"], e["model"], e["serial"]))
        save_profile(base, entries)
        save_state(base, [d for d in online if not d.get("main")])
        return f"已唤醒并自动建立 {len(entries)} 台显示器配置。"

    # Guard against accidental main display swap when the saved topology matches current hardware.
    matched_pre, missing_pre, extra_pre = match_inventory_to_profile(existing_profile, inv)
    if not missing_pre and not extra_pre:
        for idx, p in enumerate(existing_profile):
            d = matched_pre[idx]
            if bool(d.get("main")) != bool(p["main"]):
                raise Failure("当前主屏与已保存的主屏不同；为保护主屏可用，已停止（如需采用新主屏请先执行 save 或点击一次仅主显示器）。")

    # Wake all currently connected offline non-main displays (both known and newly replaced panels).
    offline_targets = [d for d in inv if not d.get("main") and not d.get("online")]
    if offline_targets:
        enable_with_1001_isolation(backend, offline_targets)
        inv = wait_until_targets_state(backend, offline_targets, True, candidates, timeout=timeout)

    online_inv = [d for d in inv if d.get("online") and d.get("active")]
    matched, missing_profile, extra_online = match_inventory_to_profile(existing_profile, online_inv)

    # Case 1: Hardware replacement / newly added display detected while online.
    if extra_online:
        entries = [display_to_profile_entry(d) for d in online_inv]
        entries.sort(key=lambda e: (not e["main"], e["x"], e["y"], e["vendor"], e["model"], e["serial"]))
        save_profile(base, entries)
        save_state(base, [d for d in online_inv if not d.get("main")])
        names = "、".join(e["name"] for e in entries)
        return f"检测到新显示器组合，{len(entries)} 台显示器均已上线，已自动更新配置（{names}）。"

    # Case 2: One or more saved displays are disconnected (and no replacement monitor was added).
    if missing_profile:
        # Still restore layout for matched displays if needed, without erasing missing monitor from profile.json.
        present_pairs = [(existing_profile[idx], matched[idx]) for idx in sorted(matched)]
        if present_pairs and not all(single_layout_matches(p, d) for p, d in present_pairs):
            try:
                backend.layout(present_pairs)
            except Failure:
                pass
        missing_names = "、".join(p["name"] for p in missing_profile)
        raise Failure(
            f"已尝试唤醒在线副屏，但未检测到已保存的显示器：{missing_names}。"
            "请检查其电源与信号线（原多显示器配置已保留；若已永久移除该显示器，可点击一次「仅主显示器」或执行 save 更新配置）。"
        )

    # Case 3: Exact hardware match across all saved displays -> verify & restore exact layout.
    for idx, p in enumerate(existing_profile):
        d = matched[idx]
        if bool(d.get("main")) != bool(p["main"]):
            raise Failure("当前主屏与已保存的主屏不同；为保护主屏可用，已停止。")

    if not all_layouts_match(existing_profile, matched):
        pairs = [(existing_profile[idx], matched[idx]) for idx in range(len(existing_profile))]
        backend.layout(pairs)
        inv = wait_until_targets_state(
            backend,
            [matched[idx] for idx in range(len(existing_profile)) if not existing_profile[idx]["main"]],
            True,
            candidates,
            timeout=timeout,
        )
        matched, _, _ = match_inventory_to_profile(existing_profile, [d for d in inv if d.get("online")])
        if not all_layouts_match(existing_profile, matched):
            raise Failure(f"{len(existing_profile)} 台显示器已上线，但分辨率/位置/刷新率核验未通过；恢复记录已保留。")

    # Refresh UUIDs in profile if a monitor was moved to a different port (same vendor/model/serial).
    uuid_updated = False
    refreshed_profile: list[dict[str, Any]] = []
    for idx, p in enumerate(existing_profile):
        d = matched[idx]
        entry = dict(p)
        if d.get("uuid") and d["uuid"] != p.get("uuid"):
            entry["uuid"] = d["uuid"]
            uuid_updated = True
        refreshed_profile.append(entry)
    if uuid_updated:
        save_profile(base, refreshed_profile)

    verified_secondaries = [
        matched[idx] for idx in range(len(existing_profile)) if not existing_profile[idx]["main"]
    ]
    save_state(base, verified_secondaries)
    return f"{len(existing_profile)} 台显示器均已上线，分辨率、刷新率、位置与旋转核验通过。"


def run_toggle(base: Path, backend: NativeBackend, timeout: float = 20.0) -> str:
    existing_profile = load_profile(base)
    existing_state = load_state(base)
    candidates = collect_probe_candidates(existing_profile, existing_state)
    inv = backend.inventory(candidates)
    ensure_main_online(inv)
    online_secondaries = [d for d in inv if not d.get("main") and d.get("online")]
    if online_secondaries:
        return run_disable(base, backend, timeout=timeout)
    return run_restore(base, backend, timeout=timeout)


def run(action: str, base: Path, backend: NativeBackend, timeout: float = 20.0) -> str:
    if action == "disable":
        return run_disable(base, backend, timeout=timeout)
    if action == "restore":
        return run_restore(base, backend, timeout=timeout)
    if action == "toggle":
        return run_toggle(base, backend, timeout=timeout)
    if action == "save":
        return run_save(base, backend)
    if action == "status":
        return run_status(base, backend, as_json=False)
    if action == "status-json":
        return run_status(base, backend, as_json=True)
    raise Failure(f"未知操作：{action}（支持 disable | restore | toggle | save | status | status-json）。")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    env_home = os.environ.get("MAC_DISPLAY_SHORTCUT_HOME")
    base = Path(env_home).expanduser().resolve() if env_home else Path(__file__).resolve().parent
    base.mkdir(parents=True, exist_ok=True)
    try:
        with (base / "display_shortcuts.lock").open("a", encoding="utf-8") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as e:
                raise Failure("已有显示器切换正在进行，请等待完成。") from e
            if len(args) != 1:
                raise Failure("用法：display_shortcuts.py <disable|restore|toggle|save|status|status-json>")
            helper_dir = Path(__file__).resolve().parent
            backend = NativeBackend(base if (base / "display_mode_helper").exists() else helper_dir)
            print(run(args[0], base, backend))
        return 0
    except (Failure, OSError, ValueError, KeyError) as e:
        print(str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

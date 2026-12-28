"""Local-only MCP client registration. Preview does not mutate client configuration."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

import tomlkit

from mempalace_evolve.desktop import DesktopError


def _targets() -> dict[str, tuple[str, Path]]:
    home = Path.home()
    if sys.platform == "win32":
        desktop = Path(os.getenv("APPDATA") or home / "AppData/Roaming")
    elif sys.platform == "darwin":
        desktop = home / "Library/Application Support"
    else:
        desktop = Path(os.getenv("XDG_CONFIG_HOME") or home / ".config")
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home)
    return {
        "cursor": ("Cursor", home / ".cursor/mcp.json"),
        "claude_desktop": ("Claude Desktop", desktop / "Claude/claude_desktop_config.json"),
        "claude_code": ("Claude Code", claude / ".claude.json"),
        "codex": ("Codex", Path(os.getenv("CODEX_HOME") or home / ".codex") / "config.toml"),
        "copilot": (
            "VS Code / Copilot",
            Path(os.getenv("COPILOT_HOME") or home / ".copilot") / "mcp-config.json",
        ),
    }


def _entry(client: str) -> dict:
    launcher = os.getenv("MEMPALACE_LAUNCHER")
    if launcher:
        exe = Path(launcher).resolve()
        sibling = exe.with_name("MemPalace-CLI.exe")
        command, args = str(sibling if sibling.is_file() else exe), ["mcp"]
    else:
        command, args = sys.executable, ["-m", "mempalace_evolve.adapters.mcp_server"]
    root = os.getenv("MEMPALACE_PATH") or os.getenv("MEMPALACE_ROOT") or "~/.mempalace"
    entry = {
        "command": command,
        "args": args,
        "env": {
            "MEMPALACE_PATH": str(Path(root).expanduser().resolve()),
            "MEMPALACE_WING": os.getenv("MEMPALACE_WING") or "global",
        },
    }
    if client in {"claude_code", "copilot"}:
        entry["type"] = "stdio"
    if client == "copilot":
        entry["tools"] = ["*"]
    return entry


def _json_object(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate JSON keys")
    return dict(pairs)


def _read(path: Path, key: str):
    if path.is_symlink():
        raise DesktopError("配置文件为符号链接，请手动配置。")
    try:
        raw = path.read_bytes() if path.exists() else None
        text = (raw or b"").decode("utf-8-sig")
        if key == "mcp_servers":
            tree = tomlkit.parse(text)
        else:
            tree = json.loads(text if text.strip() else "{}", object_pairs_hook=_json_object)
    except (ValueError, OSError, tomlkit.exceptions.TOMLKitError) as exc:
        raise DesktopError("无法读取当前配置，请检查文件格式和权限。") from exc
    if not isinstance(tree, dict) or not isinstance(tree.get(key, {}), dict):
        raise DesktopError("现有 MCP 配置格式异常，未修改文件。")
    servers = tree.get(key, {})
    if "mempalace" in servers and not isinstance(servers["mempalace"], dict):
        raise DesktopError("同名配置格式异常，未修改文件。")
    return raw, tree


def _encode(tree: dict, key: str) -> str:
    if key == "mcp_servers":
        return tomlkit.dumps(tree)
    return json.dumps(tree, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def _owned(entry: dict) -> bool:
    """Only change known MemPalace entries. Never execute an existing command."""
    cmd = str(entry.get("command", "")).replace("\\", "/").split("/")[-1].casefold()
    args = entry.get("args") or []
    return (
        (cmd in {"mempalace.exe", "mempalace-cli.exe"} and args == ["mcp"])
        or cmd in {"mempalace-mcp", "mempalace-mcp.exe"}
        or args == ["-m", "mempalace_evolve.adapters.mcp_server"]
    )


def _matches(entry: dict, expected: dict) -> bool:
    env = entry.get("env", {})
    return (
        entry.get("command") == expected["command"]
        and entry.get("args") == expected["args"]
        and entry.get("enabled", True) is not False
        and entry.get("type", "stdio") == "stdio"
        and isinstance(env, dict)
        and all(env.get(k) == v for k, v in expected["env"].items())
    )


def _commit(path: Path, raw: bytes | None, content: bytes) -> str:
    """Back up the exact original first. Never truncate a live client file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        staged = Path(tmp.name)
        tmp.write(content)
    try:
        if (path.read_bytes() if path.exists() else None) != raw or path.is_symlink():
            raise DesktopError("客户端刚刚修改了配置，请关闭客户端并刷新后重试。")
        backup = ""
        if raw is not None:
            dest = path.with_name(f"{path.name}.mempalace-{uuid4().hex[:12]}.bak")
            with os.fdopen(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(raw)
            backup = str(dest)
        staged.replace(path)
        return backup
    finally:
        staged.unlink(missing_ok=True)


async def _probe(entry: dict) -> int:
    """Check a freshly generated command with a real MCP handshake and tool list."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = {
        name: os.environ[name]
        for name in (
            "LOCALAPPDATA",
            "APPDATA",
            "MEMPALACE_EMBEDDING_BACKEND",
            "MEMPALACE_MODEL_DIR",
        )
        if name in os.environ
    }
    env.update(entry["env"])
    params = StdioServerParameters(command=entry["command"], args=entry["args"], env=env)
    with open(os.devnull, "w") as log:
        async with stdio_client(params, errlog=log) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                if not {"remember", "recall", "forget"} <= {tool.name for tool in tools}:
                    raise DesktopError("MCP 启动后缺少记忆工具。")
                return len(tools)


def _describe(client: str, name: str, path: Path) -> dict:
    key = "mcp_servers" if client == "codex" else "mcpServers"
    result = {
        "id": client,
        "name": name,
        "path": str(path),
        "detected": path.is_file()
        or (path.parent / ".claude" if client == "claude_code" else path.parent).is_dir(),
        "configured": False,
        "backup": "",
        "preview": _encode({key: {"mempalace": _entry(client)}}, key),
    }
    try:
        _, tree = _read(path, key)
        entry = tree.get(key, {}).get("mempalace")
        if entry is None:
            status = "未配置" if result["detected"] else "未检测到配置目录"
        elif not _owned(entry):
            status = "同名配置冲突"
        elif _matches(entry, _entry(client)):
            result["configured"] = True
            status = "已配置"
        else:
            status = "配置需更新或已停用"
    except DesktopError as exc:
        status = str(exc)
    result.update(status=status, message=status)
    return result


def dispatch(store, request: dict) -> dict:
    """Run in the UI bridge, outside the owner's serialized data operations."""
    targets = _targets()
    op = request.get("op")
    if op == "client_list":
        return {"clients": [_describe(k, *v) for k, v in targets.items()]}
    client = request.get("client")
    if not isinstance(client, str) or client not in targets:
        raise DesktopError("请选择受支持的客户端。")
    name, path = targets[client]
    result = _describe(client, name, path)
    if op == "client_preview":
        return result
    entry = _entry(client)
    if op == "client_test":
        try:
            count = asyncio.run(asyncio.wait_for(_probe(entry), timeout=40))
        except Exception as exc:
            raise DesktopError("MCP 连接测试失败，请检查程序位置和 MCP 依赖。") from exc
        result.update(
            count=count,
            message=f"{result['status']}。本机 MCP 握手成功，发现 {count} 个工具。"
            "请在客户端中确认已启用。",
        )
        return result

    if op not in {"client_connect", "client_disconnect"} or request.get("confirmed") is not True:
        raise DesktopError("请先确认修改所选客户端的配置。")
    key = "mcp_servers" if client == "codex" else "mcpServers"
    raw, tree = _read(path, key)
    if key not in tree:
        tree[key] = {}
    servers = tree[key]
    previous = servers.get("mempalace")
    if previous is not None and not _owned(previous):
        raise DesktopError("存在其他同名 MCP 配置，请先手动检查。")
    if op == "client_disconnect":
        if previous is None:
            return dict(result, message="当前客户端未配置 MemPalace。")
        del servers["mempalace"]
        # TOML omits an empty implicit parent when the last subtable is removed.
        if client == "codex" and not servers:
            del tree[key]
        message = "已移除 MemPalace 配置，请重启客户端。"
    else:
        if previous is not None and previous.get("enabled") is False:
            raise DesktopError("当前客户端已停用此配置，请在客户端中手动启用。")
        if previous is not None and _matches(previous, entry):
            return dict(result, message="已有相同配置，无需修改。")
        if previous is not None and (
            previous.get("type", "stdio") != "stdio"
            or "url" in previous
            or not isinstance(previous.get("env", {}), dict)
        ):
            raise DesktopError("现有条目无法安全合并，请手动检查。")
        if previous is None:
            servers["mempalace"] = entry
        else:
            # Respect a client's existing tool allowlist during an upgrade.
            previous.update({k: v for k, v in entry.items() if k not in {"env", "tools"}})
            if "tools" in entry and "tools" not in previous:
                previous["tools"] = entry["tools"]
            if "env" not in previous:
                previous["env"] = {}
            previous["env"].update(entry["env"])
        message = "已配置 MemPalace，请重启客户端并确认启用。"
    try:
        serialized = _encode(tree, key)
        check = tomlkit.parse(serialized) if client == "codex" else json.loads(serialized)
        if check != tree:
            raise DesktopError("配置校验失败，未修改文件。")
        backup = _commit(path, raw, serialized.encode("utf-8"))
    except (OSError, ValueError, tomlkit.exceptions.TOMLKitError) as exc:
        raise DesktopError("配置保存失败，请检查权限和文件格式。") from exc
    result = _describe(client, name, path)
    result.update(backup=backup, message=message + (f"\n原配置备份至 {backup}" if backup else ""))
    return result

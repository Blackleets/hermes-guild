"""GUILD channel transport — how the "channel open" notice travels.

The content of a collaboration is metadata in the registry; what
needs transport is the NOTICE to the other installation ("the owner
approved your request, the channel is open"). Two implementations
behind the same interface:

- **RelayTransport** (default): the registry's own relay. The notice
  stays as an auditable event in the registry and the other side sees
  it in their inbox. Always available; it is the network's floor.
- **HermesPeerTransport**: when the installation runs Hermes with Bot
  Mode, the notice can travel over its native peer messaging. The
  REAL CLI form (verified against Hermes v0.23.0 source,
  hermes_cli/subcommands/peer.py) is:

      hermes peer dm <peer>[/<profile>] "<message>"

  `dm` runs one synchronous turn in the remote gateway's canonical
  "Bot Chat". The target is a peer NAME registered in that Hermes'
  `bot_peers` config (`hermes peer add <name> --url … --key …`) — so
  a GUILD @handle works as the target when the counterpart is
  registered as a bot peer under the same handle. The binary is
  detected with `shutil.which`; if it is missing, the target handle
  is not a valid peer name, or the call fails, the transport
  **degrades to the relay without breaking the flow** and the result
  says so.

Selection by configuration: `transport: auto|relay|peer`
(`auto` = peer if the binary exists, relay otherwise).

Safety of the invocation (v0.8, catalog review #150708 ask 4): the
handle is validated against ^[a-z0-9_-]+$ (the registry enforces the
same grammar at profile creation, guild/registry.py HANDLE_RE) and
`--` is passed before the positional arguments, so neither the
handle nor the message can be reinterpreted as a subcommand or a
flag. (The previous form, `hermes peer <handle> <message>`, was not
a real CLI form at all: `peer` only has add/list/remove/dm/run/
status/stop subcommands, so a handle like "remove" would have
selected one.) Tested with a fake-binary double that records argv.
"""
from __future__ import annotations

import shutil
import subprocess

from . import i18n
from .registry import HANDLE_RE

SETTINGS = ("auto", "relay", "peer")


class RelayTransport:
    """The registry relay: the notice stays in the registry (event)
    and in the recipient's inbox. Needs nothing external."""
    name = "relay"

    def available(self) -> bool:
        return True

    def notify(self, handle: str, message: str) -> dict:
        return {"transport": self.name, "delivered": True,
                "detail": i18n.t("transport.relay_detail")}


class HermesPeerTransport:
    """Hermes native messaging (`hermes peer dm`) when it exists."""
    name = "peer"

    def __init__(self, binary: str | None = None):
        # Explicit binary for tests; otherwise detected on PATH.
        self.binary = binary if binary is not None else shutil.which("hermes")

    def available(self) -> bool:
        return bool(self.binary)

    def notify(self, handle: str, message: str) -> dict:
        if not self.binary:
            return {"transport": self.name, "delivered": False,
                    "detail": i18n.t("transport.peer_no_binary")}
        target = str(handle or "").strip().lstrip("@").lower()
        if not HANDLE_RE.match(target):
            # Never let an unvalidated handle near the command line:
            # without this, a handle could select a real subcommand
            # or be parsed as flags.
            return {"transport": self.name, "delivered": False,
                    "detail": i18n.t("transport.peer_bad_handle", handle=handle)}
        try:
            proc = subprocess.run(
                [self.binary, "peer", "dm", "--", target, message],
                capture_output=True, text=True, timeout=15)
        except Exception as exc:  # timeout, permissions, whatever
            return {"transport": self.name, "delivered": False,
                    "detail": i18n.t("transport.peer_exec_fail", exc=exc)}
        if proc.returncode != 0:
            return {"transport": self.name, "delivered": False,
                    "detail": i18n.t("transport.peer_exit", code=proc.returncode,
                                     err=(proc.stderr or "").strip()[:200])}
        return {"transport": self.name, "delivered": True,
                "detail": i18n.t("transport.peer_sent", handle=target)}


def get_transport(setting: str = "auto"):
    """The implementation the configuration selects."""
    setting = (setting or "auto").lower()
    if setting == "relay":
        return RelayTransport()
    peer = HermesPeerTransport()
    if setting == "peer":
        return peer
    return peer if peer.available() else RelayTransport()  # auto


def notify_channel_open(connection: dict, requester_handle: str,
                        registry=None, setting: str = "auto") -> dict:
    """Tell the requester their channel is open.

    Never raises: if the chosen transport fails (e.g. `hermes peer dm`
    errors), it degrades to the relay and the result says so. When a
    registry is passed, the notice is logged as an auditable event."""
    post_part = (i18n.t("transport.channel_post_part", post_id=connection["post_id"])
                 if connection.get("post_id") else "")
    message = i18n.t("transport.channel_message", cid=connection["id"],
                     post_part=post_part)
    transport = get_transport(setting)
    result = transport.notify(requester_handle, message)
    result = {**result, "fallback": False}
    if not result["delivered"] and transport.name == "peer":
        relay_detail = result["detail"]
        result = RelayTransport().notify(requester_handle, message)
        result = {**result, "fallback": True,
                  "detail": i18n.t("transport.fallback_wrap", detail=relay_detail)
                            + result["detail"]}
    if registry is not None:
        try:
            registry.log_event(
                connection["requester_id"], "channel_notified",
                i18n.t("transport.event_detail", cid=connection["id"],
                       transport=result["transport"])
                + (i18n.t("transport.event_fallback_suffix")
                   if result["fallback"] else ""))
        except Exception:
            pass  # the notice never breaks the flow over a log failure
    return result

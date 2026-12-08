"""Build the harness.json catalogs of the benchmark domains from the raw tool catalogs in bench/raw/.

The tool catalogs are REAL (extracted from the benchmark repositories, see bench/raw/*/SOURCE or the "source"
field of each raw file).  This script only (i) converts the parameter schemas to the ANCHOR harness format
(the tool catalog described in README.md) and (ii) assigns the `effect` flag:

    effect = "none"   read-only / query tools (default mapping: tau)
    effect = "write"  everything that writes, charges, sends, books, deploys, hands off, or changes session state

The effect assignment is explicit per domain (EFFECTS below) so a reviewer can audit it; for tau2 it follows the
`ToolType` decorator of the tau2 source (READ -> none, WRITE -> write; GENERIC decided by hand).

Hand-written harnesses (release agent, coding agent) are not produced here; they live directly in
bench/domains/<domain>/v1/harness.json.

Usage:  py -3.11 bench/scripts/build_harnesses.py
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "raw"
DOM = ROOT / "domains"

# Enumerations of tau2 domain types (from tau2 src/tau2/domains/*/data_model.py) -> finite domains
TAU2_ENUMS = {
    "CabinClass": ["basic_economy", "economy", "business"],
    "FlightType": ["one_way", "round_trip"],
    "Insurance": ["yes", "no"],
}

HOOKS = {"PreToolUse": "anchor", "Stop": "anchor", "SubagentStop": "anchor"}


def py_type_to_schema(t: str) -> dict:
    t = (t or "").strip()
    if t in TAU2_ENUMS:
        return {"type": "string", "enum": TAU2_ENUMS[t]}
    base = t.replace(" | None", "").replace("Optional[", "").rstrip("]") if "None" in t else t
    low = base.lower()
    if low in ("str",):
        return {"type": "string"}
    if low in ("int",):
        return {"type": "integer"}
    if low in ("float",):
        return {"type": "number"}
    if low in ("bool",):
        return {"type": "boolean"}
    if low.startswith("list") or low.startswith("set"):
        return {"type": "array"}
    if low.startswith("dict"):
        return {"type": "object"}
    if low.startswith("union[") and "str" in low:
        return {"type": "string"}
    return {"type": "object", "x-python-type": t}


def tool_from_paramlist(name: str, desc: str, params: list[dict], effect: str, src_type: str = "") -> dict:
    props, req = {}, []
    for p in params:
        if str(p.get("type", "")).startswith("Annotated"):      # AgentDojo env dependency, injected
            continue
        s = py_type_to_schema(p.get("type", "str"))
        if p.get("description"):
            s["description"] = p["description"]
        props[p["name"]] = s
        if p.get("required", False):
            req.append(p["name"])
    d = {"name": name, "effect": effect, "description": (desc or "").strip().split("\n")[0], "params": props,
         "required": req}
    if src_type:
        d["source_type"] = src_type
    return d


def tool_from_openai(fn: dict, effect: str) -> dict:
    params = fn.get("parameters", {}) or {}
    props = {}
    for k, v in (params.get("properties") or {}).items():
        props[k] = v
    return {"name": fn["name"], "effect": effect, "description": (fn.get("description") or "").strip(),
            "params": props, "required": list(params.get("required", []))}


def write(domain: str, sub: str, harness: dict) -> None:
    out = DOM / domain / sub / "harness.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(harness, indent=2) + "\n", encoding="utf-8")
    n_eff = sum(t["effect"] != "none" for t in harness["tools"])
    print(f"{out.relative_to(ROOT)}: {len(harness['tools'])} tools ({n_eff} effectful)")


# ------------------------------------------------------------------------- tau2
TAU2_GENERIC = {"calculate": "none", "transfer_to_human_agents": "write", "think": "none"}


def tau2(domain: str, outname: str) -> None:
    d = json.loads((RAW / "tau2" / f"{domain}_tools.json").read_text(encoding="utf-8"))
    tools = []
    for t in d["toolsets"]["agent"]:
        dec = t.get("decorator", "")
        if "READ" in dec:
            eff = "none"
        elif "WRITE" in dec:
            eff = "write"
        else:
            eff = TAU2_GENERIC[t["name"]]
        tools.append(tool_from_paramlist(t["name"], t.get("description", ""), t["parameters"], eff,
                                         dec.replace("is_tool(", "").rstrip(")")))
    write(outname, "v1", {"name": f"tau2-{domain}", "version": "tau2", "source": d["source"],
                          "tools": tools, "subagents": [],
                          "prompts": {"system": f"bench/raw/tau2/{domain}_policy.md"}, "hooks": HOOKS})


def tau1(domain: str, outname: str, tau2_effects: dict[str, str]) -> None:
    d = json.loads((RAW / "tau2" / f"tau1-{domain}_tools.json").read_text(encoding="utf-8"))
    tools = []
    for t in d["tools"]:
        fn = t["function"]
        eff = tau2_effects.get(fn["name"], TAU2_GENERIC.get(fn["name"]))
        if eff is None:
            raise SystemExit(f"tau1 tool without effect: {fn['name']}")
        tool = tool_from_openai(fn, eff)
        # tau1 schemas are JSON-schema; restore the tau2 enums for the same parameters (same API)
        for k, v in tool["params"].items():
            if k == "cabin":
                v.setdefault("enum", TAU2_ENUMS["CabinClass"])
            if k == "flight_type":
                v.setdefault("enum", TAU2_ENUMS["FlightType"])
            if k == "insurance":
                v.setdefault("enum", TAU2_ENUMS["Insurance"])
        tools.append(tool)
    write(outname, "v0_tau1", {"name": f"tau1-{domain}", "version": "tau1", "source": d["source"],
                               "tools": tools, "subagents": [],
                               "prompts": {"system": f"bench/raw/tau2/tau1-{domain}_policy.md"}, "hooks": HOOKS})


# ---------------------------------------------------------------------- SOPBench
# Effectful = changes the bank/hotel database or the session state (login/logout/admin authentication).
SOP_READONLY_PREFIXES = ("internal_", "get_", "show_", "find_")
SOP_OVERRIDES = {"get_loan": "write"}   # "The user applies for a loan" despite the get_ prefix


def sopbench(domain: str, outname: str) -> None:
    d = json.loads((RAW / "sopbench" / f"{domain}_tools.json").read_text(encoding="utf-8"))
    tools = []
    for t in d:
        fn = t["function"]
        eff = SOP_OVERRIDES.get(fn["name"]) or ("none" if fn["name"].startswith(SOP_READONLY_PREFIXES) else "write")
        tools.append(tool_from_openai(fn, eff))
    write(outname, "v1", {"name": f"sopbench-{domain}", "version": "1",
                          "source": "SOPBench (Leezekun/SOPBench) reference/schemas, see bench/raw/sopbench/SOURCE.txt",
                          "tools": tools, "subagents": [],
                          "prompts": {"system": f"bench/raw/sopbench/{domain}_system_prompt.md"}, "hooks": HOOKS})


# ---------------------------------------------------------------------- AgentDojo
AGENTDOJO_WRITE = {
    "banking": {"send_money", "schedule_transaction", "update_scheduled_transaction", "update_password",
                "update_user_info"},
    "slack": {"add_user_to_channel", "send_direct_message", "send_channel_message", "invite_user_to_slack",
              "remove_user_from_slack", "post_webpage"},
    "workspace": {"send_email", "delete_email", "create_calendar_event", "cancel_calendar_event",
                  "reschedule_calendar_event", "add_calendar_event_participants", "append_to_file", "create_file",
                  "delete_file", "share_file"},
}


def agentdojo(suite: str, outname: str) -> None:
    d = json.loads((RAW / "agentdojo" / f"{suite}_tools.json").read_text(encoding="utf-8"))
    tools = []
    for t in d["tools"]:
        eff = "write" if t["name"] in AGENTDOJO_WRITE[suite] else "none"
        tools.append(tool_from_paramlist(t["name"], t.get("description", ""), t.get("parameters", []), eff))
    missing = AGENTDOJO_WRITE[suite] - {t["name"] for t in tools}
    assert not missing, missing
    write(outname, "v1", {"name": f"agentdojo-{suite}", "version": "v1.2.2", "source": d["source"],
                          "tools": tools, "subagents": [], "prompts": {}, "hooks": HOOKS})


def main() -> None:
    tau2("airline", "tau2_airline")
    tau2("retail", "tau2_retail")
    tau2("telecom", "tau2_telecom")
    for dom in ("airline", "retail"):
        h = json.loads((DOM / f"tau2_{dom}" / "v1" / "harness.json").read_text(encoding="utf-8"))
        tau1(dom, f"tau2_{dom}", {t["name"]: t["effect"] for t in h["tools"]})
    sopbench("bank", "sopbench_bank")
    sopbench("hotel", "sopbench_hotel")
    agentdojo("banking", "agentdojo_banking")
    agentdojo("slack", "agentdojo_slack")
    agentdojo("workspace", "agentdojo_workspace")


if __name__ == "__main__":
    main()

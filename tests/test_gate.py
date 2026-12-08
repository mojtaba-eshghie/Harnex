"""Deployment gate and the conformant_sampled classification."""
import copy
import json
import shutil

from anchor.cli import main as cli_main
from anchor.refine import refines
from anchor.upgrade import (CONFORMANT, CONFORMANT_SAMPLED, REFUSED, check_upgrade, gate, load_bundle,
                            load_upgrade)


def _copy_release(release_dir, tmp_path):
    dst = tmp_path / "release"
    shutil.copytree(release_dir, dst, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    return dst


def _emit(R, capsys, upgrade="v1_to_v2.json", v2="v2"):
    cert = R / "cert.json"
    rc = cli_main(["check", str(R / "v1"), str(R / v2), "--upgrade", str(R / "upgrades" / upgrade),
                   "--format", "json", "--emit-cert", str(cert)])
    capsys.readouterr()
    assert rc == 0
    return cert


def test_gate_passes_on_untouched_bundle(release_dir, tmp_path, capsys):
    R = _copy_release(release_dir, tmp_path)
    cert = _emit(R, capsys)
    c = json.loads(cert.read_text())
    assert set(c["files"]) == {"v1_spec", "v2_spec", "v2_harness", "v2_mapping", "upgrade"}
    res = gate(R / "v1", R / "v2", R / "upgrades" / "v1_to_v2.json", c)
    assert res.ok and res.classification == CONFORMANT and res.exhaustive_O1O2 and res.reasons == []
    rc = cli_main(["gate", str(R / "v1"), str(R / "v2"), "--upgrade", str(R / "upgrades" / "v1_to_v2.json"),
                   "--cert", str(cert), "--format", "text"])
    out = capsys.readouterr().out
    assert rc == 0 and "ANCHOR gate: PASS" in out and "CONFORMANT" in out


def test_gate_rejects_certificate_without_hashes(release_dir):
    b1, b2 = load_bundle(release_dir / "v1"), load_bundle(release_dir / "v2")
    up = load_upgrade(release_dir / "upgrades" / "v1_to_v2.json")
    c = refines(b2.graph, b1.graph, up.eta, certificate=True).certificate      # legacy: no "files"
    res = gate(release_dir / "v1", release_dir / "v2", release_dir / "upgrades" / "v1_to_v2.json", c)
    assert not res.ok and res.classification == REFUSED
    assert any("no file hashes" in r for r in res.reasons)


def test_gate_detects_changed_artifacts(release_dir, tmp_path, capsys):
    R = _copy_release(release_dir, tmp_path)
    cert = _emit(R, capsys)
    c = json.loads(cert.read_text())
    # mapping drift after certification: hash mismatch AND O1 failure are both reported
    m = json.loads((R / "v2" / "mapping.json").read_text())
    m["rules"] = [r for r in m["rules"] if r["tool"] != "release"]
    (R / "v2" / "mapping.json").write_text(json.dumps(m))
    res = gate(R / "v1", R / "v2", R / "upgrades" / "v1_to_v2.json", c)
    assert not res.ok
    assert any("hash mismatch for v2_mapping" in r for r in res.reasons)
    assert any(r.startswith("O1 coverage fails") and "release" in r for r in res.reasons)
    # a cosmetic edit of the upgrade file also invalidates the certificate binding
    u = R / "upgrades" / "v1_to_v2.json"
    u.write_text(u.read_text() + "\n")
    res2 = gate(R / "v1", R / "v2", u, c)
    assert any("hash mismatch for upgrade" in r for r in res2.reasons)
    rc = cli_main(["gate", str(R / "v1"), str(R / "v2"), "--upgrade", str(u), "--cert", str(cert),
                   "--format", "json"])
    assert rc == 2 and not json.loads(capsys.readouterr().out)["ok"]


def test_gate_rejects_tampered_certificate(release_dir, tmp_path, capsys):
    R = _copy_release(release_dir, tmp_path)
    c = json.loads(_emit(R, capsys).read_text())
    t = copy.deepcopy(c)
    t["pairs"].pop()
    res = gate(R / "v1", R / "v2", R / "upgrades" / "v1_to_v2.json", t)
    assert not res.ok and any(r.startswith("O3 certificate invalid: closure") for r in res.reasons)
    # a certificate for another upgrade (v2 -> v3) does not authorise v1 -> v2
    cert23 = R / "c23.json"
    assert cli_main(["check", "--upgrade", str(R / "upgrades" / "v2_to_v3.json"), "--format", "json",
                     "--emit-cert", str(cert23)]) == 0
    capsys.readouterr()
    res2 = gate(R / "v1", R / "v2", R / "upgrades" / "v1_to_v2.json", json.loads(cert23.read_text()))
    assert not res2.ok and any(r.startswith("O3 certificate invalid") for r in res2.reasons)
    assert any("hash mismatch" in r for r in res2.reasons)


def _write_bundle(d, tools, spec, rules):
    d.mkdir(parents=True)
    (d / "harness.json").write_text(json.dumps({"tools": tools}))
    (d / "spec.dcr.json").write_text(json.dumps(spec))
    (d / "mapping.json").write_text(json.dumps({"rules": rules}))


def test_conformant_sampled_classification_and_gate(tmp_path, capsys):
    tools = [{"name": "pay", "params": {"amount": {"type": "number"}}, "required": ["amount"]}]
    spec = {"events": ["small", "big"], "relations": []}
    rules = [{"tool": "pay", "when": {"op": "le", "arg": "amount", "value": 100}, "event": "small"},
             {"tool": "pay", "event": "big"}]
    _write_bundle(tmp_path / "v1", tools, spec, rules)
    _write_bundle(tmp_path / "v2", tools, spec, rules)
    (tmp_path / "up.json").write_text(json.dumps({"name": "noop", "from": "v1", "to": "v2", "rho": []}))
    rep = check_upgrade(load_bundle(tmp_path / "v1"), load_bundle(tmp_path / "v2"), load_upgrade(tmp_path / "up.json"))
    assert rep.classification == CONFORMANT_SAMPLED and "not exhaustive" in rep.reason
    cert = tmp_path / "c.json"
    assert cli_main(["check", "--upgrade", str(tmp_path / "up.json"), "--format", "text",
                     "--emit-cert", str(cert)]) == 0
    assert "CONFORMANT_SAMPLED" in capsys.readouterr().out
    c = json.loads(cert.read_text())
    strict = gate(tmp_path / "v1", tmp_path / "v2", tmp_path / "up.json", c)
    assert not strict.ok and strict.classification == CONFORMANT_SAMPLED and not strict.exhaustive_O1O2
    lenient = gate(tmp_path / "v1", tmp_path / "v2", tmp_path / "up.json", c, allow_sampled=True)
    assert lenient.ok and lenient.reasons == []

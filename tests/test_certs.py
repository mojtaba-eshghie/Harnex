"""Addendum K: refinement certificates, verification, composition, check-chain."""
import copy
import json
import random

from harnex.cli import main as cli_main
from harnex.dcr import Marking
from harnex.refine import compose_certificates, normalize_eta, refines, verify_certificate
from harnex.upgrade import CONFORMANT, check_chain, check_upgrade, compose, load_bundle, load_upgrade
from conftest import G, random_graph
from test_refine import _random_pair


def _release(release_dir):
    b = [load_bundle(release_dir / v) for v in ("v1", "v2", "v3")]
    u = [load_upgrade(release_dir / "upgrades" / f) for f in ("v1_to_v2.json", "v2_to_v3.json")]
    return b, u


def _cert(gp, g, eta=None):
    r = refines(gp, g, eta, certificate=True)
    assert r.holds and r.certificate is not None
    return r


def test_certificate_roundtrip_and_size(release_dir):
    (b1, b2, _), (u12, _) = _release(release_dir)
    r = _cert(b2.graph, b1.graph, u12.eta)
    c = json.loads(json.dumps(r.certificate))
    assert len(c["pairs"]) == r.product_size and c["eta"]["integ"] == "test" and c["eta"]["unit"] == "tau"
    chk = verify_certificate(b2.graph, b1.graph, c, u12.eta)
    assert chk.ok and chk.pairs == r.product_size
    assert refines(b2.graph, b1.graph, u12.eta).certificate is None          # only on request


def test_no_certificate_when_refinement_fails():
    r = refines(G("ab"), G("ab", ["a ->* b"]), certificate=True)
    assert not r.holds and r.certificate is None


def test_tampered_certificates_fail(release_dir):
    (b1, b2, _), (u12, _) = _release(release_dir)
    gp, g = b2.graph, b1.graph
    c = _cert(gp, g, u12.eta).certificate
    # (a) a non-initial pair removed -> closure fails
    c_rm = copy.deepcopy(c)
    c_rm["pairs"].pop()
    res = verify_certificate(gp, g, c_rm)
    assert not res.ok and res.reason.startswith("closure") and res.failing_pair is not None
    # (b) initial pair removed
    c_init = copy.deepcopy(c)
    c_init["pairs"] = [p for p in c["pairs"] if p != [list(gp.m0), list(g.m0)]]
    assert verify_certificate(gp, g, c_init).reason.startswith("initial")
    # (c) a pair added that violates enabledness (i): some M' enabling e' with eta(e') not enabled in G's M0
    eta = normalize_eta(gp, g, u12.eta)
    added = None
    for mp_l, _ in c["pairs"]:
        mp = Marking(*mp_l)
        for e in gp.enabled_events(mp):
            if eta[e] is not None and not g.enabled(g.m0, eta[e]):
                added = [mp_l, list(g.m0)]
                break
        if added:
            break
    assert added is not None
    c_add = copy.deepcopy(c)
    c_add["pairs"].append(added)
    res = verify_certificate(gp, g, c_add)
    assert not res.ok and res.reason.startswith("enabledness") and res.failing_pair == added
    # (d) acceptance (ii): an accepting M' paired with a non-accepting M
    bad_m = list(g.marking(["build", "test", "approve", "deploy"], ["notify"],
                           ["build", "test", "notify", "rollback"]))
    c_acc = copy.deepcopy(c)
    c_acc["pairs"].append([list(gp.m0), bad_m])
    assert verify_certificate(gp, g, c_acc).reason.startswith("acceptance")
    # (e) wrong graph / wrong eta
    assert not verify_certificate(b2.graph, b2.graph, c).ok
    assert "eta" in verify_certificate(gp, g, c, {"unit": "test"}).reason


def test_random_certificates_verify():
    rng = random.Random(99)
    n_ok = 0
    for _ in range(150):
        gp, g, eta = _random_pair(rng)
        r = refines(gp, g, eta, certificate=True)
        if r.holds:
            assert verify_certificate(gp, g, r.certificate, eta).ok
            n_ok += 1
    assert n_ok >= 40


def test_composed_certificate_release_chain(release_dir):
    (b1, b2, b3), (u12, u23) = _release(release_dir)
    c12 = _cert(b2.graph, b1.graph, u12.eta).certificate
    c23 = _cert(b3.graph, b2.graph, u23.eta).certificate
    c13 = compose_certificates(c12, c23)
    u13 = compose(u12, u23, b1.graph, b2.graph, b3.graph)
    assert verify_certificate(b3.graph, b1.graph, c13, u13.eta).ok
    tampered = copy.deepcopy(c13)
    tampered["pairs"] = tampered["pairs"][:-1]
    assert not verify_certificate(b3.graph, b1.graph, tampered).ok
    try:
        compose_certificates(c23, c12)
        raise AssertionError("non-chaining certificates must be rejected")
    except ValueError:
        pass


def test_check_chain_against_reference_with_certs(release_dir):
    (b1, b2, b3), (u12, u23) = _release(release_dir)
    res = check_chain([b1, b2, b3], [u12, u23], against_reference=True, certificate=True)
    assert res["all_conformant"]
    s0, s1 = res["steps"]
    assert s1["against_reference"]["classification"] == CONFORMANT
    for k in ("cert_pairs", "cert_bytes", "cert_gen_seconds", "cert_verify_seconds"):
        assert k in s0 and k in s1
    assert s1["cert_verified"] and res["composed_certificate"]["verified"]
    fast = check_chain([b1, b2, b3], [u12, u23])
    assert fast["steps"][1]["fast_path"] == "structural"


def test_cli_cert_commands(release_dir, tmp_path, capsys):
    R = release_dir
    c12, c23, c13 = tmp_path / "c12.json", tmp_path / "c23.json", tmp_path / "c13.json"
    assert cli_main(["check", "--upgrade", str(R / "upgrades" / "v1_to_v2.json"), "--format", "json",
                     "--emit-cert", str(c12)]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["stats"]["cert_verified"] and rep["stats"]["cert_pairs"] == len(json.loads(c12.read_text())["pairs"])
    assert cli_main(["check", "--upgrade", str(R / "upgrades" / "v2_to_v3.json"), "--format", "json",
                     "--emit-cert", str(c23)]) == 0
    capsys.readouterr()
    assert cli_main(["verify-cert", str(R / "v2"), str(R / "v1"), str(c12)]) == 0
    assert json.loads(capsys.readouterr().out)["ok"]
    assert cli_main(["verify-cert", str(R / "v3"), str(R / "v1"), str(c12)]) == 1
    capsys.readouterr()
    assert cli_main(["compose-certs", str(c12), str(c23), "-o", str(c13)]) == 0
    capsys.readouterr()
    assert cli_main(["verify-cert", str(R / "v3" / "spec.dcr.json"), str(R / "v1"), str(c13)]) == 0
    capsys.readouterr()
    rc = cli_main(["check-chain", str(R / "v1"), str(R / "v2"), str(R / "v3"), "--upgrades",
                   str(R / "upgrades" / "v1_to_v2.json"), str(R / "upgrades" / "v2_to_v3.json"),
                   "--against-reference", "--certs", "--format", "text"])
    out = capsys.readouterr().out
    assert rc == 0 and "vs reference G0: CONFORMANT" in out and "verified=True" in out
    # drift in the chain is reported
    rc = cli_main(["check-chain", str(R / "v1"), str(R / "v2_drift"), "--upgrades",
                   str(R / "upgrades" / "v1_to_v2_drift.json"), "--format", "json"])
    assert rc == 2 and json.loads(capsys.readouterr().out)["steps"][0]["classification"] == "refused"

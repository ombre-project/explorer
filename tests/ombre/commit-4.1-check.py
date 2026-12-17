#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 4.1 check. Standard library only; needs Python 3.15 or newer.
# Upstream's newest code, commit 24060c9, is written for Monero's development branch (FCMP++), not for the
# Monero v0.18 that Ombre is built on: it holds the pool and the chain in a BlockchainAndPool, includes
# wallet2_basic, links the FCMP++, polyseed and utf8proc libraries, and decodes RingCT amounts with decodeRct,
# which on Monero v0.18 refuses every RingCT type but the first. Commit 4.1 builds it against Ombre:
#   - MicroCore holds the pool and the chain as Monero v0.18's core does;
#   - the explorer links only libraries that Ombre builds (not FCMP++, polyseed, utf8proc or miniupnpc);
#   - decode_ringct decodes the simple RingCT types with decodeRctSimple again;
#   - the pool is read with its receive times again: without them Ombre's pool gives 0 for every transaction;
#   - the program is called ombblocks.
# The check starts ombred on the test chain (tests/ombre/ombre_testnet.py) and the explorer with its JSON API:
#   1. tests/ombre holds the runner, ombre_testnet.py and the checks that the runner lists, all tracked by git;
#   2. the build files and src/monero_headers.h name nothing that Ombre lacks;
#   3. ombblocks --help runs and names the program;
#   4. block 1 is the claims block: its one transaction has 9,004 outputs, the testnet claims, with the hash
#      that testnet's config pins; its block and transaction pages load;
#   5. the RingCT amount that block 64's transfer pays test wallet 2 decodes with that wallet's view key;
#   6. the transfer in the pool is listed with the time the pool received it;
#   7. the front page, the mempool page, and the pages of block 64 and of its transfer load.
# Run from the explorer's source folder (the runner's chain mode builds the chain first):
#   python3.15 tests/ombre/commit-4.1-check.py --ombre <Ombre source folder>
#   (or: uv run --python 3.15 tests/ombre/commit-4.1-check.py --ombre <Ombre source folder>)
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, ast, json, os, re, subprocess, time
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
import ombre_testnet as testnet

if not os.path.isfile("src/page.h") or not os.path.isfile("tests/ombre/run-tests.py"):
    sys.exit("src/page.h not found: run this from the explorer's source folder")
p = argparse.ArgumentParser()
p.add_argument("--ombre", required=True)
p.add_argument("--ombre-bin")
p.add_argument("--chain", default=str(testnet.CHAIN))
p.add_argument("--explorer", default=str(testnet.EXPLORER))
args = p.parse_args()
OMBRE = Path(args.ombre).expanduser()
OMBRE_BIN = Path(args.ombre_bin).expanduser() if args.ombre_bin else OMBRE / "build" / "release" / "bin"
CHAIN, EXPLORER = Path(args.chain), Path(args.explorer)
GONE = re.compile(r"fcmp_pp|polyseed|utf8proc|miniupnpc|blockchain_and_pool|wallet2_basic|BlockchainAndPool")
TESTNET_CLAIMS_TX_HASH = "eb452d82098722d04313a8050b95706ad4c0db43c81eee001f0502432ba49657"   # Ombre's config
results = []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

try:
    # 1. the files of tests/ombre
    runner = Path("tests/ombre/run-tests.py").read_text()
    listed = next(ast.literal_eval(node.value) for node in ast.parse(runner).body
                  if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "CHECKS")
    want = {"run-tests.py", "ombre_testnet.py", *listed}
    have = {p.name for p in Path("tests/ombre").iterdir() if p.name != "__pycache__"}
    tracked = subprocess.run(["git", "ls-files", "-s", "tests/ombre"], capture_output=True, text=True).stdout
    modes = {line.split("\t")[1].rsplit("/", 1)[1]: line.split()[0] for line in tracked.splitlines()}
    check("tests/ombre holds the runner, ombre_testnet.py and the checks the runner lists, all tracked by git "
          "with mode 100644", have == want and all(modes.get(n) == "100644" for n in want),
          f"extra: {sorted(have - want)}, missing: {sorted(want - have)}, "
          f"untracked or not 100644: {sorted(n for n in want if modes.get(n) != '100644')}")
    # 2. what Ombre does not have
    named = {f: GONE.findall(Path(f).read_text()) for f in ("CMakeLists.txt", "cmake/FindMonero.cmake",
                                                            "src/monero_headers.h", "src/MicroCore.h")}
    check("the build files, src/monero_headers.h and src/MicroCore.h name no library or header that Ombre lacks",
          not any(named.values()), "; ".join(f"{f}: {', '.join(sorted(set(n)))}" for f, n in named.items() if n))
    # 3. the program
    r = subprocess.run([str(EXPLORER.resolve()), "--help"], capture_output=True, text=True, timeout=60)
    check("ombblocks --help runs and names the program", EXPLORER.name == "ombblocks" and r.returncode == 0
          and r.stdout.startswith("ombblocks"), f"{EXPLORER.name}, exit {r.returncode}: {r.stdout[:60]!r}")
    record = json.loads((CHAIN / "chain.json").read_text())
    claims_hash = record["block1"]["claims_tx_hash"]
    transfer, pooled = record["transfer"], record["pooled"]
    wallet2 = record["wallets"][1]
    with testnet.Daemon(OMBRE_BIN, CHAIN) as daemon:
        with testnet.Explorer(EXPLORER, ["--daemon-url", daemon.url, "--enable-json-api"], CHAIN) as ex:
            # 4. block 1 and the claims
            blk = ex.api("/api/block/1")["data"]
            txs = [t["tx_hash"] for t in blk.get("txs", [])]
            check("block 1 has one transaction: the claims, with testnet's BLOCK1_CLAIMS_TX_HASH",
                  txs == [claims_hash] == [TESTNET_CLAIMS_TX_HASH], f"{txs}")
            tx = ex.api(f"/api/transaction/{claims_hash}")["data"]
            outputs = tx.get("outputs", [])
            total = sum(o["amount"] for o in outputs)
            check("the claims transaction has 9,004 outputs, worth 150,000,000 OMB, block 1's claims total",
                  len(outputs) == 9004 and total == record["block1"]["claims_total"] == 150_000_000 * 10**9,
                  f"{len(outputs)} outputs, {total} atomic units")
            status, page, took = ex.get("/block/1")
            check("the page of block 1 loads and names the claims transaction", status == 200 and claims_hash in page,
                  f"HTTP {status}, {took:.1f} s")
            status, page, took = ex.get(f"/tx/{claims_hash}")
            check("the page of the claims transaction loads, with its 9,004 outputs",
                  status == 200 and "9004 output(s)" in page, f"HTTP {status}, {took:.1f} s")
            # 5. a RingCT amount, decoded with a view key
            found = ex.api(f"/api/outputs?txhash={transfer['tx_hash']}&address={wallet2['address']}"
                           f"&viewkey={wallet2['view_secret']}&txprove=0")["data"]
            mine = [o["amount"] for o in found.get("outputs", []) if o.get("match")]
            check("test wallet 2's view key finds its output in block 64's transfer and decodes its RingCT amount, "
                  "12.345678912 OMB", mine == [transfer["amount"]] == [testnet.TRANSFER], f"matched amounts {mine}")
            # 6. the pool, with receive times
            pool = ex.api("/api/mempool")["data"].get("txs", [])
            stamps = {t["tx_hash"]: t.get("timestamp", 0) for t in pool}
            stamp = stamps.get(pooled["tx_hash"], 0)
            check("the pool's transfer is listed with the time the pool received it",
                  pooled["tx_hash"] in stamps and time.time() - 30 * 86400 < stamp <= time.time() + 600,
                  f"{len(pool)} transaction(s); timestamp {stamp}")
            # 7. other pages
            loads = {path: ex.get(path)[0] for path in ("/", "/mempool", f"/block/{transfer['height']}",
                                                        f"/tx/{transfer['tx_hash']}")}
            check("the front page, the mempool page and the pages of block 64 and of its transfer load",
                  all(s == 200 for s in loads.values()), ", ".join(f"{p}: {s}" for p, s in loads.items()))
except Exception as e:
    check("check completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED.")
    sys.exit(1)
print(f"\nALL {passed} CHECKS PASSED")

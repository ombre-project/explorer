#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 4.2 check. Standard library only; needs Python 3.15 or newer, and a C++ compiler (c++, or $CXX).
# After commit 4.1 the explorer ran on Ombre's chain as Monero's explorer:
#   - it divided amounts by 10^12, Monero's coin, so it showed every amount 1,000 times too small, and printed
#     them through a double, which loses the last digits of an amount of millions of OMB with 9 decimal places;
#   - it looked for the daemon on Monero's RPC ports (18081, 28081, 38081) and listened on every address;
#   - its search took the network of an address from the first letter of Monero's addresses, so it refused
#     every testnet and stagenet address of Ombre ('F', 'G', 'K', 'L');
#   - it refused to check the claims of block 1 with a view key: upstream checks at most 2,048 outputs;
#   - its emission monitor, below height 10,000, rescanned, saved and printed every second, not every minute;
#   - its key image and output key checkers read Monero's older wallet files, not Ombre's;
#   - its pages, help and README spoke of Monero and XMR, and its Docker files built Monero.
# Commit 4.2 makes it Ombre's: amounts printed exactly from the integer, with Ombre's 9 decimal places
# (src/amounts.h); the daemon on the network's RPC port from Ombre's config, and 127.0.0.1 to listen on; the
# network of an address found by Ombre's own parser; the claims exempt from the limit; the loop fixed; the two
# checkers off; Ombre and OMB in its pages, help and README; no Docker files.
# The check compiles src/amounts.h on its own, then starts ombred on the test chain and the explorer:
#   1. src/amounts.h prints amounts exactly, rounds half up, and never prints more than the coin's decimal places;
#   2. the claims transaction's page shows its 9,004 claims, 150,000,000 OMB, with 9 decimal places;
#   3. test wallet 1's view key finds its claim in the claims transaction: 6000.000000000 OMB;
#   4. test wallet 2's view key decodes the 12.345678912 OMB that block 64's transfer pays it;
#   5. no page says Monero, XMR or piconero, or shows Monero's sign;
#   6. the search shows a testnet and a mainnet address, each with its own network;
#   7. by default it asks the testnet daemon on 127.0.0.1:29744, and listens on 127.0.0.1 only; its --help names
#      no Monero port or folder;
#   8. asked for the key image and output key checkers, it says they stay off, and their pages are not there;
#   9. its emission, block 0 on, is the daemon's coinbase sum of the same blocks, and the front page shows it;
#      once it has caught up below height 10,000 it prints its total once a minute, not every second;
#  10. the Docker files are gone, and README.md builds and runs ombblocks against Ombre.
# Run from the explorer's source folder (the runner's chain mode builds the chain first):
#   python3.15 tests/ombre/commit-4.2-check.py --ombre <Ombre source folder>
#   (or: uv run --python 3.15 tests/ombre/commit-4.2-check.py --ombre <Ombre source folder>)
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, html, http.server, json, os, re, shutil, socket, subprocess, tempfile, threading, time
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
TESTNET_RPC_PORT = 29744                            # Ombre's testnet RPC port, config::testnet::RPC_DEFAULT_PORT
MONERO_WORDS = re.compile(r"\b(monero|xmr|piconero)\b", re.I)
MONERO_SIGN = "ɱ"                              # the letter that Monero uses as its sign
AMOUNT_CASES = [                                    # atomic units, places, decimals asked for, expected
    (12_345_678_123_456_789, 9, 9, "12345678.123456789"),     # 17 significant digits: a double prints ...787
    (12_345_678_123_456_789, 9, 3, "12345678.123"),
    (12_345_678_123_456_789, 9, 6, "12345678.123457"),         # rounded half up
    (999_999_999, 9, 3, "1.000"),
    (1, 9, 9, "0.000000001"),
    (0, 9, 9, "0.000000000"),
    (10**18, 9, 9, "1000000000.000000000"),                    # MONEY_SUPPLY
    (2**64 - 1, 9, 9, "18446744073.709551615"),
    (2**64 - 1, 9, 0, "18446744074"),
    (12_345_678_912, 9, 12, "12.345678912"),                   # Monero's 12 asked for: Ombre has 9
]
FORMAT_CASES = [("{:0.6f}", 6), ("{:0.12f}", 12), ("{:0.3f}", 3), ("{}", 9), ("{:.}", 9)]
results = []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def visible(page: str) -> str:
    """The text a reader sees: no style sheet, no tags, entities decoded, spaces folded."""
    page = re.sub(r"<style.*?</style>", " ", page, flags=re.S)
    page = re.sub(r"<!--.*?-->", " ", page, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)))

def amounts_test() -> tuple[bool, str]:
    cxx = os.environ.get("CXX") or shutil.which("c++") or shutil.which("g++")
    if not cxx:
        return False, "no C++ compiler (c++, g++ or $CXX)"
    lines = ['#include "amounts.h"', "#include <cstdio>", "int main() {"]
    for amount, places, decimals, _ in AMOUNT_CASES:
        lines.append(f'  std::printf("%s\\n", xmreg::exact_amount_to_str({amount}ULL, {places}, {decimals}).c_str());')
    for fmt, _ in FORMAT_CASES:
        lines.append(f'  std::printf("%u\\n", xmreg::decimals_in_format("{fmt}", 9));')
    lines.append("}")
    with tempfile.TemporaryDirectory(prefix="ombblocks-4.2-") as tmp:
        (Path(tmp) / "t.cpp").write_text("\n".join(lines) + "\n")
        built = subprocess.run([cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-I", "src", "-o", f"{tmp}/t",
                                f"{tmp}/t.cpp"], capture_output=True, text=True, timeout=300)
        if built.returncode:
            return False, f"{cxx} failed: {built.stderr.strip()[-300:]}"
        got = subprocess.run([f"{tmp}/t"], capture_output=True, text=True, timeout=60).stdout.split()
    want = [c[3] for c in AMOUNT_CASES] + [str(c[1]) for c in FORMAT_CASES]
    wrong = [f"{w} -> {g}" for w, g in zip(want, got) if w != g]
    return got == want, "; ".join(wrong) or f"{len(want)} cases with {Path(cxx).name}"

def listening_addresses(port: int) -> set[str]:
    """The local addresses that listen on a TCP port, from /proc/net/tcp and tcp6."""
    found = set()
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            rows = Path(table).read_text().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            local, state = row.split()[1], row.split()[3]
            address, hexport = local.split(":")
            if state == "0A" and int(hexport, 16) == port:            # 0A: LISTEN
                if len(address) == 8:
                    found.add(socket.inet_ntop(socket.AF_INET, bytes.fromhex(address)[::-1]))
                else:
                    raw = b"".join(bytes.fromhex(address[i:i + 8])[::-1] for i in range(0, 32, 8))
                    found.add(socket.inet_ntop(socket.AF_INET6, raw))
    return found

try:
    # 1. exact amounts
    ok, detail = amounts_test()
    check("src/amounts.h prints amounts exactly, rounds half up and prints no more than the coin's 9 places",
          ok, detail)
    record = json.loads((CHAIN / "chain.json").read_text())
    claims_hash = record["block1"]["claims_tx_hash"]
    transfer = record["transfer"]
    w1, w2 = record["wallets"][0], record["wallets"][1]
    block1 = testnet.load_block1(OMBRE)
    with testnet.Daemon(OMBRE_BIN, CHAIN) as daemon:
        with testnet.Explorer(EXPLORER, ["--daemon-url", daemon.url, "--enable-json-api",
                                         "--enable-emission-monitor", "--enable-pusher"], CHAIN) as ex:
            started = time.monotonic()
            # 2. the claims, 9 decimal places
            status, page, took = ex.get(f"/tx/{claims_hash}")
            text = visible(page)
            check("the claims transaction's page shows its 9,004 claims, 150,000,000 OMB, with 9 decimal places",
                  status == 200 and "9004 output(s) for total of 150000000.000000000 OMB" in text
                  and " 6000.000000000 " in text and " 16660.000000000 " in text, f"HTTP {status}, {took:.1f} s")
            # 3. a claim, found with a view key
            status, page, took = ex.post("/myoutputs", {"tx_hash": claims_hash, "xmr_address": w1["address"],
                                                        "viewkey": w1["view_secret"]})
            text = visible(page)
            check("test wallet 1's view key finds its claim among the 9,004: 6000.000000000 OMB",
                  status == 200 and "incoming OMB): 6000.000000000 " in text and "too many outputs" not in text,
                  f"HTTP {status}, {took:.1f} s" + ("" if "incoming OMB" in text else f": {text[:160]}"))
            # 4. a RingCT amount, decoded
            status, page, _ = ex.post("/myoutputs", {"tx_hash": transfer["tx_hash"], "xmr_address": w2["address"],
                                                     "viewkey": w2["view_secret"]})
            decoded = visible(page)
            check("test wallet 2's view key decodes the 12.345678912 OMB that block 64's transfer pays it",
                  status == 200 and "incoming OMB): 12.345678912 " in decoded, f"HTTP {status}")
            # 5. no Monero on the pages
            pages = ["/", "/block/1", f"/block/{transfer['height']}", f"/tx/{transfer['tx_hash']}",
                     f"/tx/{record['pooled']['tx_hash']}", "/mempool", "/search?value=nothing", "/rawtx"]
            texts = {"the view key page": (200, decoded)}
            for path in pages:
                status, page, _ = ex.get(path)
                texts[path] = (status, visible(page))
            found = {}
            for path, (status, text) in texts.items():
                text = text.replace("onion-monero-blockchain-explorer", "")
                words = sorted({m.group(0) for m in MONERO_WORDS.finditer(text)})
                if status != 200 or words or MONERO_SIGN in text:
                    found[path] = f"HTTP {status} {words}{' sign' if MONERO_SIGN in text else ''}"
            check("no page says Monero, XMR or piconero, or shows Monero's sign: " + ", ".join(texts),
                  not found, "; ".join(f"{p}: {w}" for p, w in found.items()))
            # 6. the search, by Ombre's own address parser
            mainnet = block1.network_config("mainnet")["standard"]
            spend = block1.hash_to_scalar(b"Ombre testnet claims test wallet 1")
            view = block1.hash_to_scalar(spend.to_bytes(32, "little"))
            main_address = block1.address(mainnet, block1.public_key(spend), block1.public_key(view))
            shown = {}
            for label, address in (("testnet", w1["address"]), ("mainnet", main_address)):
                status, page, _ = ex.get(f"/search?value={address}")
                text = visible(page)
                shown[label] = status == 200 and "Cant parse" not in text and address in text
            check("the search shows test wallet 1's testnet address and its mainnet twin, not 'Cant parse'",
                  all(shown.values()), f"{shown}; mainnet {main_address[:12]}...")
            # 9. the emission
            deadline = time.monotonic() + 120
            while True:
                emission = ex.api("/api/emission")["data"]
                if emission.get("blk_no", 0) >= record["height"] - 4 or time.monotonic() > deadline:
                    break
                time.sleep(2)
            counted = emission.get("blk_no", 0) + 1
            sums = daemon.rpc("get_coinbase_tx_sum", {"height": 0, "count": counted})
            status, page, _ = ex.get("/")
            coinbase = emission.get("coinbase", -1)
            thousandths = (coinbase + 500_000) // 10**6                 # OMB to 3 places, rounded half up
            shown_total = f"Ombre emission (fees) is {thousandths // 1000}.{thousandths % 1000:03d} "
            check("the emission, block 0 on, is the daemon's coinbase sum of the same blocks, and the front page "
                  "shows it", coinbase == sums["emission_amount"] and emission.get("fee") == sums["fee_amount"]
                  and coinbase > record["block1"]["claims_total"] and shown_total in visible(page),
                  f"{counted} blocks: explorer {coinbase} and {emission.get('fee')}, daemon "
                  f"{sums['emission_amount']} and {sums['fee_amount']}")
            time.sleep(max(0.0, 20 - (time.monotonic() - started)))
            printed = ex.output().count("current emission:")
            check("caught up below height 10,000, the emission monitor prints its total once a minute, not every "
                  "second", 1 <= printed <= 2, f"{printed} times in {time.monotonic() - started:.0f} s")
        # 7. the defaults: the daemon's port, the address it listens on
        received = []

        class Listener(http.server.BaseHTTPRequestHandler):
            def answer(self):
                received.append(f"{self.command} {self.path}")
                self.send_response(500)
                self.end_headers()

            do_GET = do_POST = answer

            def log_message(self, *a):
                pass

        try:
            fake = http.server.ThreadingHTTPServer(("127.0.0.1", TESTNET_RPC_PORT), Listener)
        except OSError as e:
            fake = None
            check(f"by default it asks the testnet daemon on 127.0.0.1:{TESTNET_RPC_PORT}", False,
                  f"that port is taken ({e}): stop the testnet daemon that holds it")
        if fake is not None:
            threading.Thread(target=fake.serve_forever, daemon=True).start()
            try:
                with testnet.Explorer(EXPLORER, [], CHAIN) as ex:
                    deadline = time.monotonic() + 60
                    while not received and time.monotonic() < deadline:
                        time.sleep(0.5)
                    addresses = listening_addresses(ex.port)
            finally:
                fake.shutdown()
                fake.server_close()
            check(f"by default it asks the testnet daemon on 127.0.0.1:{TESTNET_RPC_PORT}", bool(received),
                  f"requests: {received[:3]}")
            check("by default it listens on 127.0.0.1 only", addresses == {"127.0.0.1"}, f"{sorted(addresses)}")
        helped = subprocess.run([str(EXPLORER.resolve()), "--help"], capture_output=True, text=True, timeout=60).stdout
        stale = [w for w in ("18081", "28081", "38081", "bitmonero", "Monero", "0.0.0.0)") if w in helped]
        check("its --help names no Monero port, folder or name, and 127.0.0.1 as the address to listen on",
              not stale and "(=127.0.0.1)" in helped and "~/.ombre/lmdb" in helped, f"{stale}")
        # 8. the two checkers
        with testnet.Explorer(EXPLORER, ["--daemon-url", "127.0.0.1:1", "--enable-key-image-checker",
                                         "--enable-output-key-checker"], CHAIN) as ex:
            said = "cannot read the export files of Ombre's wallet" in ex.output()
            gone = {path: ex.get(path)[0] for path in ("/rawkeyimgs", "/rawoutputkeys")}
        check("asked for the key image and output key checkers, it says they stay off, and their pages are not there",
              said and all(s == 404 for s in gone.values()), f"said: {said}; {gone}")
    # 10. the files
    readme = Path("README.md").read_text()
    docker = [f for f in ("Dockerfile", ".dockerignore", "docker-compose.yml") if Path(f).exists()]
    check("the Docker files are gone, and README.md builds and runs ombblocks against Ombre", not docker
          and "./ombblocks" in readme and "MONERO_DIR=$HOME/ombre" in readme and "monerod" not in readme
          and not re.search(r"docker[ -](build|compose|run)", readme, re.I), f"still there: {docker}")
except Exception as e:
    check("check completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED.")
    sys.exit(1)
print(f"\nALL {passed} CHECKS PASSED")

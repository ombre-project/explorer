#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# The private Ombre testnet that the explorer's checks read, and the programs they start. Standard library only;
# needs Python 3.15 or newer. The checks import it; run on its own, it builds the chain.
#
# The chain (build/testnet-chain, made once by build_chain, then reused):
#   block 1       the synthetic testnet claims block of Ombre's utils/ombre/block1.py: 9,004 outputs whose
#                 transaction hash is testnet's BLOCK1_CLAIMS_TX_HASH. Four of the claims belong to test wallets
#                 whose private keys are public (block1.py's synthetic_testnet_keys); the rest nobody can spend;
#   blocks 2-63   mined through the daemon's calc_pow RPC at testnet's minimum difficulty, dated 60 s apart in
#                 the past, so that block 1's test claims (unlocked at height 61) become spendable;
#   block 64      a transfer of 12.345678912 OMB from test wallet 1 to test wallet 2;
#   the pool      a transfer of 3.000000001 OMB from test wallet 3 to test wallet 4, never mined.
# chain.json records the hashes, the keys and the amounts. The daemon and wallet logs stay beside it.
# It takes Ombre's programs from <Ombre source>/build/release/bin and block1.py from <Ombre source>.
#
# Daemon starts ombred, offline, on that chain; Explorer starts the explorer on it. Both listen on free ports of
# 127.0.0.1 only and are stopped when their `with` block ends.
#
# Build the chain on its own, from the explorer's source folder:
#   python3.15 tests/ombre/ombre_testnet.py --ombre <Ombre source folder>
#   (or: uv run --python 3.15 tests/ombre/ombre_testnet.py --ombre <Ombre source folder>)
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, importlib.util, json, os, shutil, signal, socket, subprocess, threading, time
import urllib.error, urllib.parse, urllib.request
from pathlib import Path

CHAIN = Path("build/testnet-chain")
EXPLORER = Path("build/ombblocks")
SPACING = 60                    # seconds between the blocks' timestamps: Ombre's target, so difficulty stays low
SPENDABLE = 63                  # block 1's claims unlock at height 61 and are spendable 10 blocks on
TRANSFER = 12_345_678_912       # 12.345678912 OMB: all nine decimal places
POOLED = 3_000_000_001          # 3.000000001 OMB


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def load_block1(ombre: Path):
    spec = importlib.util.spec_from_file_location("block1", ombre / "utils" / "ombre" / "block1.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def json_rpc(url: str, method: str, params=None, timeout: float = 600):
    body = json.dumps({"jsonrpc": "2.0", "id": "0", "method": method, "params": params or {}}).encode()
    req = urllib.request.Request(f"http://{url}/json_rpc", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        reply = json.load(r)
    if "error" in reply:
        raise RuntimeError(f"{method}: {reply['error']}")
    return reply["result"]


def wait_rpc(url: str, method: str, proc: subprocess.Popen, seconds: float = 300):
    end = time.monotonic() + seconds
    while True:
        try:
            return json_rpc(url, method, timeout=10)
        except Exception:
            if proc.poll() is not None:
                raise RuntimeError(f"{method}: the program ended with exit code {proc.returncode}")
            if time.monotonic() > end:
                raise
            time.sleep(1)


class Program:
    """A program that runs in its own session and logs to a file; stopped with SIGTERM, then SIGKILL."""

    def __init__(self, name: str, cmd: list[str], log: Path, cwd: Path | None = None):
        self.name, self.cmd, self.log_path, self.cwd = name, cmd, log, cwd
        self.proc: subprocess.Popen | None = None

    def start(self):
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log = open(self.log_path, "w")
        self.proc = subprocess.Popen(self.cmd, cwd=self.cwd, stdin=subprocess.DEVNULL, stdout=self.log,
                                     stderr=subprocess.STDOUT, start_new_session=True)
        return self

    def stop(self):
        if self.proc is None:
            return
        if self.proc.poll() is None:
            os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
                self.proc.wait()
        self.log.close()

    def output(self) -> str:
        self.log.flush()
        return self.log_path.read_text(errors="replace")


class Daemon(Program):
    """ombred on the test chain: testnet, offline, RPC on a free port of 127.0.0.1."""

    def __init__(self, ombre_bin: Path, chain: Path = CHAIN):
        self.rpc_port, p2p = free_port(), free_port()
        self.url = f"127.0.0.1:{self.rpc_port}"
        super().__init__("ombred", [str(ombre_bin / "ombred"), "--testnet", "--offline", "--non-interactive",
                                    "--no-zmq", "--data-dir", str((chain / "daemon").resolve()),
                                    "--rpc-bind-ip", "127.0.0.1", "--rpc-bind-port", str(self.rpc_port),
                                    "--p2p-bind-ip", "127.0.0.1", "--p2p-bind-port", str(p2p),
                                    "--log-level", "0"],
                         chain / "logs" / f"ombred-{self.rpc_port}.log")

    def rpc(self, method: str, params=None):
        return json_rpc(self.url, method, params)

    def __enter__(self):
        self.start()
        wait_rpc(self.url, "get_info", self.proc)
        return self

    def __exit__(self, *exc):
        self.stop()


class Explorer(Program):
    """The explorer on the test chain's database, with the given options, on a free port of 127.0.0.1.
    It runs in its own folder, where its templates are."""

    def __init__(self, binary: Path, options: list[str], chain: Path = CHAIN, wait_for_page: bool = True):
        self.port = free_port()
        self.wait_for_page = wait_for_page
        lmdb = (chain / "daemon" / "testnet" / "lmdb").resolve()
        super().__init__("explorer", [str(binary.resolve()), "--testnet", "--bc-path", str(lmdb),
                                      "--port", str(self.port), *options],
                         (chain / "logs" / f"explorer-{self.port}.log").resolve(), cwd=binary.resolve().parent)

    def __enter__(self):
        self.start()
        if self.wait_for_page:
            end = time.monotonic() + 120
            while True:
                try:
                    if self.get("/")[0] == 200:
                        break
                except OSError:
                    pass
                if self.proc.poll() is not None:
                    raise RuntimeError(f"the explorer ended with exit code {self.proc.returncode}: "
                                       f"{self.output()[-300:]}")
                if time.monotonic() > end:
                    raise RuntimeError("the explorer did not answer within 120 s")
                time.sleep(0.5)
        return self

    def __exit__(self, *exc):
        self.stop()

    def request(self, path: str, form: dict | None = None, timeout: float = 120) -> tuple[int, str, float]:
        """GET, or POST when a form is given: (HTTP status, page text, seconds it took)."""
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data)
        started = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read().decode("utf-8", "replace"), time.monotonic() - started
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace"), time.monotonic() - started

    def get(self, path: str, timeout: float = 120) -> tuple[int, str, float]:
        return self.request(path, None, timeout)

    def post(self, path: str, form: dict, timeout: float = 120) -> tuple[int, str, float]:
        return self.request(path, form, timeout)

    def api(self, path: str) -> dict:
        status, text, _ = self.get(path)
        if status != 200:
            raise RuntimeError(f"{path}: HTTP {status}")
        return json.loads(text)


def mine_next(daemon: Daemon, block1, address: str, timestamp: int, workers: int) -> dict:
    """Mines the next block, dated `timestamp`, by searching its nonce through the daemon's calc_pow RPC."""
    t = daemon.rpc("get_block_template", {"wallet_address": address, "reserve_size": 0})
    blob, hashing = bytearray.fromhex(t["blocktemplate_blob"]), bytearray.fromhex(t["blockhashing_blob"])
    major, i = block1.read_varint(blob, 0)
    _, i = block1.read_varint(blob, i)
    _, j = block1.read_varint(blob, i)                     # the template's timestamp is bytes i..j
    stamp = block1.varint(timestamp)
    if len(stamp) != j - i:
        raise RuntimeError("the timestamp's varint changed its length")
    blob[i:j] = stamp
    hashing[i:j] = stamp
    nonce_at = j + 32                                       # after the hash of the previous block
    difficulty = int(t["wide_difficulty"], 16)
    found, errors, done = [], [], threading.Event()

    def search(nonce: int):
        try:
            while not done.is_set():
                attempt = bytearray(hashing)
                attempt[nonce_at:nonce_at + 4] = nonce.to_bytes(4, "little")
                h = daemon.rpc("calc_pow", {"major_version": major, "height": t["height"],
                                            "block_blob": attempt.hex(), "seed_hash": t["seed_hash"]})
                if int.from_bytes(bytes.fromhex(h), "little") * difficulty < 2**256:
                    found.append(nonce)
                    done.set()
                nonce += workers
        except Exception as e:
            errors.append(e)
            done.set()

    threads = [threading.Thread(target=search, args=(n,)) for n in range(workers)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    if not found:
        raise RuntimeError(f"the nonce search failed: {errors[0] if errors else '?'}")
    blob[nonce_at:nonce_at + 4] = found[0].to_bytes(4, "little")
    result = daemon.rpc("submit_block", [blob.hex()])
    if result.get("status") != "OK":
        raise RuntimeError(f"submit_block: {result}")
    return daemon.rpc("get_last_block_header")["block_header"]


def build_chain(ombre: Path, ombre_bin: Path, chain: Path = CHAIN, say=print) -> dict:
    """Builds the test chain in `chain` and returns its record, chain.json."""
    record_path = chain / "chain.json"
    if record_path.is_file():
        return json.loads(record_path.read_text())
    shutil.rmtree(chain, ignore_errors=True)                # a run that was stopped half way
    chain.mkdir(parents=True)
    block1 = load_block1(ombre)
    wallets = block1.synthetic_testnet_keys()
    miner = wallets[0]["address"]
    workers = max(2, min(8, os.cpu_count() or 2))
    record = {"network": "testnet", "wallets": wallets}
    started = time.monotonic()
    with Daemon(ombre_bin, chain) as daemon:
        base = int(time.time()) - SPACING * (SPENDABLE + 30)
        manifest = block1.synthetic_testnet_manifest()
        claims = block1.claims_transaction(manifest, "testnet")
        blob, _ = block1.mine(daemon.url, claims, miner, base - SPACING)
        if daemon.rpc("submit_block", [blob.hex()]).get("status") != "OK":
            raise RuntimeError("the daemon refused block 1")
        header = daemon.rpc("get_block_header_by_height", {"height": 1})["block_header"]
        record["block1"] = {"hash": header["hash"], "claims_tx_hash": header["miner_tx_hash"], "claims": 9004,
                            "claims_total": claims["total"]}
        say(f"block 1 {header['hash']}, claims transaction {header['miner_tx_hash']}")
        for height in range(2, SPENDABLE + 1):
            h = mine_next(daemon, block1, miner, base + SPACING * (height - 1), workers)
            if height % 10 == 0:
                say(f"block {h['height']} at difficulty {int(h['wide_difficulty'], 16):,}, "
                    f"{time.monotonic() - started:.0f} s")
        wallet_port = free_port()
        wallet_url = f"127.0.0.1:{wallet_port}"
        wallet_dir = (chain / "wallets").resolve()
        wallet_dir.mkdir()
        rpc = Program("ombre-wallet-rpc", [str(ombre_bin / "ombre-wallet-rpc"), "--testnet", "--daemon-address",
                                           daemon.url, "--trusted-daemon", "--wallet-dir", str(wallet_dir),
                                           "--rpc-bind-ip", "127.0.0.1", "--rpc-bind-port", str(wallet_port),
                                           "--disable-rpc-login", "--log-level", "0"],
                      chain / "logs" / "ombre-wallet-rpc.log").start()
        try:
            wait_rpc(wallet_url, "get_version", rpc.proc)

            def send(k_from: int, k_to: int, amount: int) -> dict:
                w = wallets[k_from - 1]
                json_rpc(wallet_url, "generate_from_keys", {
                    "filename": f"test{k_from}", "password": "", "address": w["address"],
                    "spendkey": w["spend_secret"], "viewkey": w["view_secret"], "restore_height": 0})
                json_rpc(wallet_url, "refresh")
                sent = json_rpc(wallet_url, "transfer", {"destinations": [
                    {"amount": amount, "address": wallets[k_to - 1]["address"]}], "get_tx_key": True})
                json_rpc(wallet_url, "close_wallet")
                return {"tx_hash": sent["tx_hash"], "tx_key": sent["tx_key"], "amount": amount, "fee": sent["fee"],
                        "from": k_from, "to": k_to}

            record["transfer"] = send(1, 2, TRANSFER)
            h = mine_next(daemon, block1, miner, base + SPACING * SPENDABLE, workers)
            record["transfer"]["height"] = h["height"]
            say(f"block {h['height']} holds the transfer {record['transfer']['tx_hash']}")
            record["pooled"] = send(3, 4, POOLED)
            say(f"the pool holds the transfer {record['pooled']['tx_hash']}")
        finally:
            rpc.stop()
        info = daemon.rpc("get_info")
        record["height"], record["pool_size"] = info["height"], info["tx_pool_size"]
    say(f"chain height {record['height']}, {record['pool_size']} transaction in the pool; "
        f"{time.monotonic() - started:.0f} s")
    record_path.write_text(json.dumps(record, indent=1))
    return record


def main() -> int:
    p = argparse.ArgumentParser(description="Builds the private Ombre testnet that the explorer's checks read.")
    p.add_argument("--ombre", required=True, help="Ombre's source folder, with its programs in build/release/bin")
    p.add_argument("--ombre-bin", help="Ombre's programs (default <Ombre source>/build/release/bin)")
    p.add_argument("--chain", default=str(CHAIN), help=f"folder for the chain (default {CHAIN})")
    args = p.parse_args()
    ombre = Path(args.ombre).expanduser()
    ombre_bin = Path(args.ombre_bin).expanduser() if args.ombre_bin else ombre / "build" / "release" / "bin"
    if not (ombre / "utils" / "ombre" / "block1.py").is_file() or not (ombre_bin / "ombred").is_file():
        sys.exit(f"{ombre} is not an Ombre source folder with its programs built in {ombre_bin}")
    record = build_chain(ombre, ombre_bin, Path(args.chain), lambda s: print(s, flush=True))
    print(f"CHAIN READY: height {record['height']}, {record['pool_size']} transaction in the pool")
    return 0


if __name__ == "__main__":
    sys.exit(main())

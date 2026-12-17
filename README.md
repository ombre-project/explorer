# Ombre blockchain explorer

`ombblocks` is the block explorer of Ombre v2.0.0 'Phoenix'. It is a fork of
[onion-monero-blockchain-explorer](https://github.com/moneroexamples/onion-monero-blockchain-explorer)
(`xmrblocks`), taken from its `master` branch at commit `24060c95762211b34b9a94ee2d9f6ac46f47b437`
(2026-09-29), under the same BSD 3-Clause license (see `LICENSE`).

Its pages are made on the server: no JavaScript, no cookies, no trackers, no images. It reads the chain and the
pool straight from the daemon's LMDB database, read-only, and asks the daemon's RPC for the rest: network
information, fee estimates, alternative blocks, and, with `--enable-pusher`, to send a transaction. It links
Ombre's own libraries, so whatever it computes (amounts, addresses, hashes, rewards) comes from Ombre's code.

## What the fork changes

- It builds against Ombre. Upstream's newest code is written for Monero's development branch (FCMP++); Ombre is
  built on Monero v0.18, so the fork uses v0.18's interfaces again, and decodes RingCT amounts as v0.18 needs.
- Amounts have Ombre's 9 decimal places and are printed exactly, from the integer (`src/amounts.h`); upstream
  printed them through a `double`, which loses the last digits of an amount of millions of OMB.
- Defaults: the daemon at `127.0.0.1` on the network's RPC port (19744 on mainnet, 29744 on testnet, 39744 on
  stagenet, taken from Ombre's config); the database in `~/.ombre/lmdb` (`~/.ombre/testnet/lmdb`,
  `~/.ombre/stagenet/lmdb`); the explorer listens on `127.0.0.1:8081` only.
- Block 1, the claims, is shown and counted like any other block. A claimant can check an output of it with the
  address and the private view key, although the transaction has thousands of outputs.
- The emission monitor no longer rescans and saves every second while the chain is below height 10,000.
- The pages say Ombre and OMB; the program is `ombblocks`.
- Off: the key image and output key checkers, which cannot read the export files of Ombre's wallet, and the
  RandomX page, which upstream turns off too. The Docker files are gone: they built Monero.

## Building

It needs an Ombre source folder whose programs are built (`make release`, with `USE_SINGLE_BUILDDIR=1`), because
it links the static libraries in that folder's `build/release`, and the same system packages as Ombre. On
Debian 13, from this folder, with `~/ombre` standing for that Ombre folder:

```bash
cmake -S . -B build -D CMAKE_BUILD_TYPE=Release -D MONERO_DIR=$HOME/ombre
nice -n 19 make -C build -j4
```

Compiling `main.cpp` takes about 3 GB of memory on its own; the whole build takes about 3 minutes on 2 cores. To
link another build of Ombre, add `-D MONERO_BUILD_DIR=<that build folder>`.

## Running

The program reads its page templates from `templates/` in the folder it runs in, so start it in `build/`:

```bash
cd build
./ombblocks
./ombblocks --testnet
./ombblocks --stagenet
```

Then open <http://127.0.0.1:8081>. `./ombblocks --help` lists every option. The ones most often needed:

| Option | What it does |
| --- | --- |
| `-b`, `--bc-path` | the LMDB folder, if not the default one |
| `-d`, `--daemon-url` | the daemon's RPC, if not `127.0.0.1` on the network's port |
| `--daemon-login` | `user:password` for the daemon's RPC |
| `-p`, `--port`; `-x`, `--bindaddr` | where the explorer listens (`8081`; `127.0.0.1`) |
| `--enable-json-api` | the JSON API below |
| `--enable-emission-monitor` | counts the coins made so far, shown on the front page |
| `--enable-pusher` | a page that sends a raw transaction in hex to the daemon, such as the `raw_ombre_tx` file of `ombre-wallet-cli --do-not-relay`; the transaction sets of Ombre's wallet are encrypted with its view key and cannot be read here |
| `--enable-mixin-details` | ring members' ages and their own rings on transaction pages |
| `--enable-as-hex` | links to blocks and transactions in hex |
| `--testnet-url`, `--stagenet-url`, `--mainnet-url` | links to the explorers of the other networks |
| `--ssl-crt-file`, `--ssl-key-file` | HTTPS |

## On a public server

- Keep it on `127.0.0.1` and put a reverse proxy in front, with TLS and rate limits: the view key and transaction
  key forms and the JSON API cost CPU on every request. For an onion service, point it at `127.0.0.1:8081`; an
  explorer that also listened on the server's public address would show where the onion service runs.
- It can run as its own user that may only read the daemon's LMDB folder. The emission monitor then cannot save
  its progress there and counts from block 0 again after each start.

## The emission monitor

With `--enable-emission-monitor` the explorer adds up every block's coinbase from block 0: the 20 OMB of the
genesis block, block 1's claims and the mined rewards, with the fees apart, up to the newest block it has seen
(it looks once a minute). The front page shows the total, and `/api/emission` gives it in atomic units. Compare
it with the daemon: for a total "as of block N", `print_coinbase_tx_sum 0 <N + 1>` (from block 0, N + 1 blocks).
The monitor saves its progress, without the 3 newest blocks in case they are replaced, in `emission_amount.txt`
in the LMDB folder, so one explorer per network uses it.

## JSON API

`--enable-json-api` turns it on. Amounts are integers in atomic units (1 OMB = 10^9). The fields keep upstream's
names (many start with `xmr_`), so upstream's README documents the answers.

| Request | Answer |
| --- | --- |
| `/api/transaction/<hash>`, `/api/detailedtransaction/<hash>`, `/api/rawtransaction/<hash>` | a transaction |
| `/api/block/<height or hash>`, `/api/rawblock/<height or hash>` | a block |
| `/api/transactions?page=0&limit=25` | the newest blocks' transactions |
| `/api/mempool?page=0&limit=25` | the pool |
| `/api/search/<height, hash or address>` | what it finds |
| `/api/outputs?txhash=<hash>&address=<address>&viewkey=<private view key>&txprove=0` | the transaction's outputs that belong to the address (with `txprove=1` and the transaction's private key: the outputs paid to it) |
| `/api/outputsblocks?address=<address>&viewkey=<private view key>&startblock=<height>&endblock=<height>&mempool=0` | the address's outputs in those blocks (and the pool, with `mempool=1`) |
| `/api/networkinfo`, `/api/feeestimate`, `/api/emission`, `/api/version` | the network, the fee, the emission, this explorer |

## Tests

`tests/ombre/` holds a regression check for each of the fork's commits and their runner. The checks read a
private Ombre testnet whose block 1 is the testnet claims block (9,004 outputs), built once with Ombre's
programs; `--ombre` names an Ombre source folder whose programs are built:

```bash
python3.15 tests/ombre/run-tests.py selftest
python3.15 tests/ombre/run-tests.py --ombre $HOME/ombre chain
python3.15 tests/ombre/run-tests.py --ombre $HOME/ombre checks
```

The chain takes about 20 minutes on 2 cores, once; it stays in `build/testnet-chain`. They need Python 3.15 and
nothing outside its standard library (`uv run --python 3.15 tests/ombre/run-tests.py ...` works too).

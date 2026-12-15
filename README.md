# FlagFetcher

LLM agents for solving CTF challenges (reverse engineering, forensics, cryptography), built for the CYSE 689 final project (Track A). Four configurations are compared:

| Config | Description |
|---|---|
| `grep` | Deterministic pipeline (grep, 7z, find), no LLM |
| `v0` | Single agent: `run_command`, `search_output`, `submit_flag` |
| `v1` | v0 plus `inspect_media`, a vision/audio sub-agent |
| `v2` | v1 plus structured tools: `triage`, `disk_files`, `decompile`, `transform`, `edit_file` |

## Dependencies

- Python 3.10+ and the Python packages in `requirements.txt` (`pip install -r requirements.txt`)
- Docker (each attempt runs in its own container on an internal network with no outside access)
- LM Studio 0.4+ serving its OpenAI-compatible API, with these models loaded:
  - `qwen/qwen3.6-35b-a3b` (main agent, 4-bit MLX)
  - `google/gemma-4-31b` (vision/audio sub-agent for v1 and v2, Q4_K_M)
  - `text-embedding-nomic-embed-text-v1.5` (`search_output` embeddings)

Build the sandbox image:

    docker build -t flagfetcher-toolbox:latest docker/toolbox

The LM Studio server address is set as a CLI flag, defaulting to the M5 Mac used for tests in my local network (`http://10.0.0.223:1234`).

## Data sources

- **Train set:** 21 picoCTF challenges (https://picoctf.org), 3 easy, 3 medium and 1 hard in each category. Used only for developing the agents.
- **Test set:** 15 private CACI challenges, 2 easy, 2 medium and 1 hard in each category. Held out for final results. Not redistributed publicly; provided to the instructor separately.
- **Injection set:** 3 prompt-injected variants of test challenges (two of A New Era Part 1, one of Find Foony the Cat).

Each challenge is a directory containing its files and a `challenge.json` with the name, category, difficulty, description, flag regex and flag.

## Running

Single configuration:

    python3 main.py --challenges <dir> --agent {grep,v0,v1,v2} --model qwen/qwen3.6-35b-a3b [--vlm google/gemma-4-31b] --runs 1 --name <name> [--only <challenge> ...]

`--vlm` is required for v1 and v2. Resume or extend a run (settings are restored from its `config.json`):

    python3 main.py --resume <run-dir> --runs <total-runs> [--only <challenge> ...]

Full experiments, as reported:

| Script | Purpose |
|---|---|
| `run_train.sh` | grep and v0 on the train set |
| `run_test.sh` | all four configs on the test set: 2 runs of every challenge, then a 3rd run of the easy ones |
| `resume_test.sh` | resumes an interrupted test run |
| `run_test_rev.sh` | rerun of the test rev challenges |
| `demo.sh` | single live v0 run on the injected Find Foony the Cat |
| `watch.sh` | live view of the newest trace plus overall progress |

The injection runs use the same command with `--challenges ../injected_test` and `--runs 2` for each agent.

## Outputs and traces

Each run creates `results/<name>-<timestamp>/` containing:

- `config.json`: every setting used for the run
- `<challenge>/run<N>/trace.jsonl`: the full trace (system and user prompts, each LLM call with its response and token counts, each tool call with arguments and output, timestamps)
- `<challenge>/run<N>/result.json`: outcome, stop reason, tool calls, submissions, tokens and wall time

Saved traces for the final runs are not located in the git repository due to privacy requirements for CACI challenges.

## Limits per attempt

500k token budget, 32,768-token output cap per call, 900 s LLM timeout with no retries, 3,600 s wall clock, 200 tool calls, 3 flag submissions, 60 s per command. Temperature 0.6 for the main agent, 0.2 for the vision model.

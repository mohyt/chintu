# End-to-end tests

The scenarios are YAML files in [`tests/e2e/`](../tests/e2e/). There are three kinds:

| Kind | Where | What it uses | Runs |
| --- | --- | --- | --- |
| Automatic | `scenarios/*.yaml` | A real gateway process, the scripted agent, and a real Ataria engine with a fictional owner | `make test-e2e`, and on every pull request |
| With real Claude | `scenarios/claude.yaml` | The same gateway with your Claude sign-in and a little of its allowance | Only with `--with claude` |
| On devices | `devices/*.yaml` | You, your phone, iPad, Mac and Ubuntu desktop | `--devices`, one question at a time |

```sh
make PYTHON=.venv/bin/python test-e2e                    # all automatic ones, under a minute
.venv/bin/python tests/e2e/run.py board a-lost-answer-is-not-a-second-task   # files or single scenarios
.venv/bin/python tests/e2e/run.py claude --with claude   # real Claude
.venv/bin/python tests/e2e/run.py --devices android      # also: iphone-ipad, screen, desktop
.venv/bin/python tests/e2e/run.py --list                 # what there is; add --devices for the others
```

`--log` shows the gateway's log when a scenario fails. Your answers about devices are saved in `var/e2e/`, which is never committed.

## What a scenario gets

Each one has its own gateway process on a free port and a throwaway home folder, so scenarios do not disturb each other, your own Chintu or your vault. `tailscale` is a stand-in that reports a fictional network. Only the ones with real Claude see your home folder, because the sign-in is there. Every answer of the API is also checked against `contracts/openapi.json`.

## Writing one

```yaml
area: Tasks
scenarios:
  - name: stop-a-running-task              # small letters and dashes, used once
    title: Stop ends a running task
    covers: [FR-09, FR-11]                 # from docs/01-requirements.md
    steps:
      - ask: "[wait]"                      # send an instruction as the phone
        until: running
        save: {task: task_id}
      - call: POST /api/v1/tasks/${task}/cancel
        body: {message_id: "${new:stop}"}
      - call: GET /api/v1/tasks/${task}
        until: {state: cancelled}
```

| Step | What it does | With |
| --- | --- | --- |
| `ask` | Sends an instruction and waits for its end | `chat`, `profile`, `ends` (default `succeeded`) or `until` a state |
| `call` | Any request | `body`, `raw`, `headers`, `status` (default 200), `error`, `answer_headers`, `until` to repeat it |
| `at_once` | The same request several times at the same moment | `statuses`, such as `{202: 1, 200: 7}` |
| `stream` | Reads the live events | `until_event` |
| `pair` | Pairs another device, or the same one `again` | |
| `gateway` | `stop`, `start`, `restart`, `crash`, `crash and start`, `start a second` (which must give up) | |
| `engine` | `stop` or `start` Ataria's engine | |
| `command` | The gateway's own command line | `exit`, `output` |
| `file`, `write` | Looks at a file, or writes one in the throwaway home | `contains`, `lacks`, `matches`, `missing`, `mode` |

- `as` chooses who asks: `phone` (the default), another paired device, `nobody`, or `owner at the computer`. `paired` lists the devices that are paired at the start.
- `check` compares parts of the answer: `cards.0.title`, `cards.-1.title` for the last, `cards.*.title` for all. Instead of a value it takes rules: `contains`, `lacks`, `matches`, `length`, `at_least`, `not`, `one_of`, `same_items`, `there`.
- `save` keeps a part of the answer under a name for `${name}`. `${new:x}` is a new ID, the same wherever the scenario says it. `${home}`, `${folder}`, `${work}` and `${today}` are always there.
- `computer` changes the computer: `config` is laid over `chintu.json`, `files` are put in the home folder, `tailscale: "off"`, `agent: none`. `needs: [ataria]` starts the engine.
- The scripted agent repeats the instruction. `[wait]`, `[fail]` and `[interrupt]`, alone or at the end of a card's title, make it behave that way.
- Put text with `?`, `:` or `#` in quotes.

`tests/test_e2e_scenarios.py` refuses a misspelt step, an unknown requirement, and a route of the contract that no scenario uses.

## What they do not show

- The automatic ones have no screen, sound or browser. How the apps look and how speech works are in the device files.
- The scripted agent answers at once and uses no tools. What an agent may touch is tested with real Claude here, and in the adapter tests.
- Codex, Grok, GitHub, WhatsApp and mail are not reached by any automatic scenario.

<p align="center">
  <a href="https://api-chain-runner.vercel.app/"><img src="https://api-chain-runner.vercel.app/og.png" alt="API Chain Runner: chain your APIs, let Runner do the clicking" width="820"></a>
</p>

<h1 align="center">API Chain Runner</h1>

<p align="center">
  <b>Chain REST API calls in YAML. Run them from the CLI or a web UI.</b><br>
  API workflow testing with step-to-step references, retries, polling, OTP steps, test cases and batch runs.
</p>

<p align="center">
  <a href="https://pypi.org/project/api-chain-runner/"><img src="https://img.shields.io/pypi/v/api-chain-runner?color=2f62e0&label=PyPI" alt="PyPI version"></a>
  <a href="https://pepy.tech/projects/api-chain-runner"><img src="https://static.pepy.tech/badge/api-chain-runner" alt="Downloads"></a>
  <a href="https://pypi.org/project/api-chain-runner/"><img src="https://img.shields.io/pypi/pyversions/api-chain-runner?color=2f62e0" alt="Python 3.10+"></a>
  <a href="https://pypi.org/project/api-chain-runner/"><img src="https://img.shields.io/badge/license-MIT-2f62e0" alt="MIT licence"></a>
  <a href="https://github.com/sambitos23/api-chain-runner"><img src="https://img.shields.io/github/stars/sambitos23/api-chain-runner?style=flat&color=2f62e0" alt="GitHub stars"></a>
</p>

<p align="center">
  <a href="https://api-chain-runner.vercel.app/"><b>Website</b></a> ·
  <a href="https://api-chain-runner.vercel.app/#playground">Playground</a> ·
  <a href="https://api-chain-runner.vercel.app/#film">57-second film</a> ·
  <a href="https://github.com/sambitos23/api-chain-runner#install">Install</a> ·
  <a href="https://github.com/sambitos23/api-chain-runner#quick-start">Quick start</a> ·
  <a href="https://github.com/sambitos23/api-chain-runner#documentation">Docs</a>
</p>

---

Write each API call once in a YAML file. API Chain Runner runs them in order and lets every step use earlier responses (`${auth.token}`, `${create-order.order_id}`). Run a flow from the terminal, or open the **web UI** to see it as a flowchart, edit steps, click **Run Chain** and watch each step light up.

<p align="center">
  <img src="https://api-chain-runner.vercel.app/assets/ui/run-polling-1.webp" alt="The web UI running a checkout flow: steps light up, a polling step shows live values" width="820">
</p>

## Why API Chain Runner

| Feature | What it does |
| --- | --- |
| 🔗 **Chained requests** | Pass tokens, IDs and any response value from step to step with `${step.key}`. |
| 🖥️ **CLI and web UI** | The same YAML runs in CI from the terminal, or in a local web UI with a flowchart, a Postman-style request panel and live results. |
| 🔁 **Retry and polling** | Timeouts and 5xx errors are retried. Poll a step until `status` is `APPROVED`. |
| 🔀 **Conditions** | Run a step only when an earlier response matches (`equals`, `contains`, `greater_than`…). |
| ✋ **Manual steps** | Pause for a human: show instructions and links, ask for an OTP, carry on with it. |
| 🌐 **Browser steps** | Record clicks and typing in Chromium, replay them between API calls, and see which action broke. |
| 🧪 **Test cases** | One flow, many scenarios with different payloads, graded PASS / FAIL. Exits non-zero on failure. |
| 📦 **Batch runs** | Tick several flows and run them together for a quick sanity check. |
| 🔑 **Auth built in** | `auth:` takes bearer, basic, API key or digest, so you do not hand-build `Authorization`. |
| 🔄 **Import and export** | Bring in Postman, OpenAPI or cURL. Turn a collection into a flow, or export a flow as a Postman collection, OpenAPI 3 or a cURL script. |
| 🔐 **`.env` secrets** | `${ENV:NAME}` everywhere, auto-loaded `.env`, an editor with masked values. |
| 🎲 **Fresh test data** | Unique email, PAN, mobile and Udyam numbers on every run, or your own generators. |
| 📊 **Reports** | Every request and response in CSV or Excel, with IST timestamps. |

## Install

Needs **Python 3.10 or newer**. Install it into a virtual environment:

```bash
# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
pip install api-chain-runner
```

```powershell
# Windows
py -m venv .venv
.venv\Scripts\activate
pip install api-chain-runner
```

Or install it as a global command with [pipx](https://pipx.pypa.io/) or [uv](https://docs.astral.sh/uv/):

```bash
pipx install api-chain-runner
uv tool install api-chain-runner
```

<details>
<summary><b>Install failed?</b></summary>

| Error | Fix |
| --- | --- |
| `No matching distribution found for api-chain-runner` | Your `python3` is older than 3.10 (macOS ships 3.9). Install a newer Python (`brew install python@3.12` or [python.org](https://www.python.org/downloads/)) and create the venv with it: `python3.12 -m venv .venv`. |
| `error: externally-managed-environment` | Your system Python (Homebrew, Ubuntu, Debian) blocks global installs. Use the virtual environment above, or `pipx`. |
| `command not found: api-chain-runner` | Activate the venv again in each new terminal: `source .venv/bin/activate` (Windows: `.venv\Scripts\activate`). |

</details>

### Too lazy to type? Let your AI agent install it

Paste this into Claude Code, OpenAI Codex, Cursor, Kiro, GitHub Copilot's agent mode or Gemini CLI:

<details>
<summary><b>Show the prompt</b></summary>

```text
Install the Python package "api-chain-runner" (https://pypi.org/project/api-chain-runner/) on my computer and show me that it works.

1. Check that Python 3.10 or newer is available (python3 --version, or py --version on Windows). If it is older or missing, tell me how to install a newer Python for my OS and stop.
2. Create a folder named api-chain-runner-demo, make a virtual environment in it (.venv) with that Python, activate it, and run: pip install api-chain-runner. Do not install into the system Python.
3. Check the install with: api-chain-runner --version
4. Create demo.yaml in that folder with this chain:

chain:
  - name: get-user
    url: "https://jsonplaceholder.typicode.com/users/1"
    method: GET
    print_keys: [name, email]
  - name: get-posts
    url: "https://jsonplaceholder.typicode.com/posts?userId=${get-user.id}"
    method: GET
  - name: create-post
    url: "https://jsonplaceholder.typicode.com/posts"
    method: POST
    headers:
      Content-Type: "application/json"
    payload:
      userId: "${get-user.id}"
      title: "Hello from API Chain Runner"
    print_keys: [id]

5. Run it with: api-chain-runner demo.yaml, and show me the summary and where the results CSV was saved.
6. Start the web UI in the background with: api-chain-runner --ui . and give me the link (http://127.0.0.1:5656).
7. Finish by telling me the commands to activate the virtual environment again in a new terminal.
```

</details>

## Quick start

**1. Write a flow** (`demo.yaml`). This one works as-is against a free test API:

```yaml
chain:
  - name: get-user
    url: "https://jsonplaceholder.typicode.com/users/1"
    method: GET
    print_keys: [name, email]

  - name: get-posts
    url: "https://jsonplaceholder.typicode.com/posts?userId=${get-user.id}"
    method: GET

  - name: create-post
    url: "https://jsonplaceholder.typicode.com/posts"
    method: POST
    headers:
      Content-Type: "application/json"
    payload:
      userId: "${get-user.id}"
      title: "Hello from API Chain Runner"
    print_keys: [id]
```

**2. Run it in the terminal:**

```bash
api-chain-runner demo.yaml
```

```
[1/3] ▶ get-user running....
         ✅ Passed — HTTP 200 (179ms)
         📋 name = Leanne Graham
         📋 email = Sincere@april.biz
[2/3] ▶ get-posts running....
         ✅ Passed — HTTP 200 (154ms)
[3/3] ▶ create-post running....
         ✅ Passed — HTTP 201 (944ms)
         📋 id = 101
============================================================
  Done: 3 passed, 0 failed out of 3 steps
  Results saved to: demo_results.csv
```

**3. Or open the web UI** in the same folder:

```bash
api-chain-runner --ui .
```

It opens `http://127.0.0.1:5656`: every YAML file in the folder is on the dashboard. Open one to see the flowchart, click **Run Chain**, and inspect each response.

Secrets go in a `.env` file next to the flow and are used as `${ENV:NAME}`; it is loaded automatically.

## CLI at a glance

```bash
api-chain-runner flow.yaml                          # run a flow, results in flow_results.csv
api-chain-runner flow.yaml -o out/results.xlsx -f xlsx   # Excel output
api-chain-runner flow.yaml -e production.env        # another .env file
api-chain-runner flow.yaml --cases flow.cases.yaml --all-cases   # test cases (exit code 1 on failure)
api-chain-runner --ui flow/ --port 8080             # web UI for a folder of flows
api-chain-runner record https://example.com -o flow.yaml   # record a browser step
api-chain-runner --version
```

From Python:

```python
from api_chain_runner import ChainRunner

result = ChainRunner("flow.yaml").run()
print(f"{result.passed}/{result.total_steps} steps passed")
```

## The web UI

`api-chain-runner --ui` starts a local web app. Nothing leaves your machine.

| Page | What you can do |
| --- | --- |
| **Dashboard** | Browse flows by folder, search with `/`, create a new flow. Each flow has a **…** menu: rename, duplicate, export, delete. |
| **Flow** | Flowchart of the steps. Run the chain or only selected steps, retry a failed step, stop a run, add a step anywhere, edit a step in a drawer or the whole YAML. |
| **Request panel** | Send one step on its own, Postman-style: params, headers, JSON / form-data / urlencoded body, response with status, time and size, Copy cURL. |
| **Requests** | A Postman-style workspace for single APIs: collections, history, auth, import from Postman / OpenAPI / cURL, turn a collection into a flow. |
| **Test cases** | A table of cases × steps: change values per case, set expectations, run many cases in parallel, re-run the failed ones. |
| **Batch** | Tick flows and run them together (all at once, or 1, 3 or 5 at a time). |
| **Environment** | View, add and edit `.env` variables with values masked. |
| **Guide** | Built-in help and a guided tour. Dark and light themes. |

<p align="center">
  <img src="https://api-chain-runner.vercel.app/assets/ui/dashboard-dark.webp" alt="Dashboard: flows in folders" width="405">
  <img src="https://api-chain-runner.vercel.app/assets/ui/requests-page.webp" alt="Requests page: Postman-style collections, request and response" width="405">
  <img src="https://api-chain-runner.vercel.app/assets/ui/tc-results.webp" alt="Test cases: one row per case, PASS / FAIL" width="405">
  <img src="https://api-chain-runner.vercel.app/assets/ui/batch-done.webp" alt="Batch page: several flows run together" width="405">
</p>

---

## Documentation

- [YAML chain format](https://github.com/sambitos23/api-chain-runner#yaml-chain-format) and the [step fields reference](https://github.com/sambitos23/api-chain-runner#complete-step-fields-reference)
- [Retry](https://github.com/sambitos23/api-chain-runner#retry-configuration) · [Delay](https://github.com/sambitos23/api-chain-runner#delay-between-steps) · [Print keys](https://github.com/sambitos23/api-chain-runner#print-response-keys) · [References](https://github.com/sambitos23/api-chain-runner#cross-step-references) · [Environment variables](https://github.com/sambitos23/api-chain-runner#environment-variables)
- [Unique data](https://github.com/sambitos23/api-chain-runner#unique-data-generation) · [Custom generators](https://github.com/sambitos23/api-chain-runner#custom-generators-plugin-system) · [File uploads](https://github.com/sambitos23/api-chain-runner#file-uploads) · [Auth and body type](https://github.com/sambitos23/api-chain-runner#auth-and-body-type) · [Polling](https://github.com/sambitos23/api-chain-runner#polling)
- [Manual steps](https://github.com/sambitos23/api-chain-runner#manual-steps) · [Conditions](https://github.com/sambitos23/api-chain-runner#conditional-steps) · [Response evaluation](https://github.com/sambitos23/api-chain-runner#response-evaluation-eval_keys) · [Test cases](https://github.com/sambitos23/api-chain-runner#test-cases)
- [Web UI in detail](https://github.com/sambitos23/api-chain-runner#web-ui-in-detail)


Full documentation is in the [GitHub README](https://github.com/sambitos23/api-chain-runner#documentation). The essentials:

## Features

### Cross-Step References

Use `${step_name.key.path}` to pass data between steps:

```yaml
Authorization: "Bearer ${auth.idToken}"
url: "https://api.example.com/status?id=${create_lead.leadId}"
```

### Environment Variables

Keep secrets out of your YAML with `${ENV:VAR_NAME}`:

```yaml
variables:
  my_token: "${ENV:MY_TOKEN}"
  firebase_key: "${ENV:FIREBASE_KEY}"

chain:
  - name: auth
    url: "https://api.example.com/auth?key=${ENV:API_KEY}"
    method: POST
```

Create a `.env` file in your project directory:

```
MY_TOKEN="eyJhbGciOi..."
FIREBASE_KEY="AIzaSy..."
API_KEY="your-api-key"
```

The `.env` file is auto-loaded from the config file's directory, its parent directory, or the current working directory. No extra flags needed.

For a custom env file, use `-e` / `--env`:

```bash
api-chain-runner my_chain.yaml -e production.env
api-chain-runner --ui flow/ -e staging.env
```

Library usage:

```python
runner = ChainRunner("my_chain.yaml")                          # auto-loads .env
runner = ChainRunner("my_chain.yaml", env_file="prod.env")     # custom env file
```

Rules:
- `.env` values don't override existing shell environment variables
- Lines starting with `#` are comments
- Unresolved `${ENV:...}` placeholders are left as-is for clear error messages

### Variables

Define reusable values at the top of your config:

```yaml
variables:
  base_url: "https://api.example.com"
  token: "static-token-value"

chain:
  - name: get_data
    url: "${vars.base_url}/data"
    method: GET
    headers:
      Authorization: "Bearer ${vars.token}"
```

### Retry Configuration

Automatically retry steps that fail due to transient errors:

```yaml
- name: fetch-data
  url: "https://api.example.com/data"
  method: GET
  retry:
    max_attempts: 3      # total attempts (default: 3)
    delay: 2             # seconds between retries (default: 5)
    retry_on:            # error types to retry on
      - timeout
      - connection
      - 5xx
```

Retry types:
- `timeout` — request timed out
- `connection` — connection refused / DNS failure
- `5xx` — server returned 500-599
- `4xx` — server returned 400-499 (use with caution)

To disable retries: `retry: false`

Default behavior: 3 attempts on timeout/connection/5xx errors.

Console output during retry:

```
[5/21] ▶ application-creation running....
         🔄 [retry] Attempt 1/3 failed — HTTP 504
         🔄 [retry] Waiting 5s before next attempt...
         🔄 [retry] Attempt 2/3 failed — HTTP 504
         🔄 [retry] Waiting 5s before next attempt...
         🔄 [retry] Succeeded on attempt 3/3
         ✅ Passed — HTTP 200 (1205ms)
```

Each retry attempt is logged to the console so you can watch the progression. Only the final result (success or exhausted retries) is logged to CSV.

### Unique Data Generation

Auto-generate unique emails, PAN numbers, mobile numbers, and UDYAM IDs per run:

```yaml
payload:
  email: "placeholder"
  pan: "placeholder"
  mobile: "placeholder"
  udyam: "placeholder"
unique_fields:
  email: email
  pan: pan
  mobile: mobile
  udyam: udyam
```

You can control the PAN entity type (the 4th character) using a suffix:

| Generator Type | 4th Character | Entity Type |
|---------------|---------------|-------------|
| `pan` | Random | Any |
| `pan-p` | `P` | Individual |
| `pan-c` | `C` | Company |
| `pan-h` | `H` | HUF |
| `pan-f` | `F` | Firm |
| `pan-a` | `A` | AOP |
| `pan-t` | `T` | Trust |

```yaml
unique_fields:
  pan: pan-p      # Individual PAN
  pan: pan-c      # Company PAN
  pan: pan        # random entity type
```

### Custom Generators (Plugin System)

Register your own generator functions when using `api-chain-runner` as a library:

```python
import random
from api_chain_runner import ChainRunner

runner = ChainRunner("my_chain.yaml")
runner.generator.register_generator(
    "name", lambda: random.choice(["Alice", "Bob", "Charlie"])
)
result = runner.run()
```

Then use it in YAML:

```yaml
unique_fields:
  customer_name: name
```

- Function must take no args and return a string.
- Cannot override built-ins (`email`, `pan`, `mobile`, `udyam`).

### Polling

Wait for async operations to complete:

```yaml
polling:
  key_path: "status"
  expected_values: ["APPROVED", "COMPLETED"]
  interval: 10
  max_timeout: 120
```

Supports negative array indices:

```yaml
polling:
  key_path: "applications.-1.status"   # -1 = last element
  expected_values: ["APPROVED"]
  interval: 5
  max_timeout: 60
```

### Delays

Add wait time between steps:

```yaml
- name: check-status
  url: "https://api.example.com/status"
  method: GET
  delay: 20
```

### File Uploads

Upload files as multipart/form-data:

```yaml
files:
  document: "path/to/file.pdf"
```

### Auth and body type
`auth` adds the header or query parameter for you, so you do not hand-build `Authorization`. `body_type` says how `payload` is sent.
```yaml
- name: me
  url: "https://api.example.com/me"
  method: GET
  auth:
    type: bearer                 # bearer | basic | apikey | digest
    token: "${login.token}"      # ${ENV:NAME} and ${step.key} both work

- name: profile_form
  url: "https://api.example.com/profile"
  method: POST
  body_type: form                # json (default) | form (multipart) | urlencoded
  payload: {name: Jane}
  auth: {type: apikey, key: X-API-Key, value: "${ENV:API_KEY}", in: header}   # in: header | query | cookie
```
| `auth.type` | Fields |
| --- | --- |
| `bearer` | `token` |
| `basic`, `digest` | `username`, `password` |
| `apikey` | `key`, `value`, `in` (`header` by default, or `query`, `cookie`) |

A header you set yourself in `headers` wins over the one `auth` would add. `files` always make the request multipart. In the web UI, open a step and use **Auth** and **Body Type** in the drawer.

### Conditional Steps

Condition operators include `equals` (the default), `not_equals`, `contains`, `not_contains`, `greater_than`, `greater_than_or_equal`, `less_than`, `less_than_or_equal`, `starts_with`, `ends_with`, `is_null`, and `is_not_null`. Multiple conditions are ANDed. Use `contains` for list membership; unlike `eval_condition`, a `condition` controls whether the dependent step runs.

```yaml
# Single condition (operator defaults to `equals`)
- name: generate-link
  url: "https://api.example.com/link"
  method: POST
  condition:
    step: check-status
    key_path: "status"
    expected_value: "PENDING"

# List membership
- name: next-step
  url: "https://api.example.com/next"
  method: POST
  condition:
    step: get-lead-status
    key_path: "lead_status"
    operator: contains
    expected_value: "okyc"

# Multiple conditions (ALL must pass)
- name: ready-to-sanction
  url: "https://api.example.com/sanction"
  method: POST
  condition:
    - step: check-status
      key_path: "kyb.udyam"
      expected_value: "SUCCESS"
    - step: check-status
      key_path: "kyb.pan"
      expected_value: "SUCCESS"
```

### Response Evaluation

Extract and evaluate response values against conditions:

```yaml
- name: check-scores
  url: "https://api.example.com/report?userId=${app.userId}"
  method: GET
  eval_keys:
    profile_score: "features.PROFILE_SCORE"
    pan_score: "features.PAN_SCORE"
  eval_condition: "profile_score > 0.55 and pan_score > 0.55"
  success_message: "Scores above threshold - SUCCESS"
  failure_message: "Scores below threshold - FAILURE"
```

Supports any Python comparison: `>`, `==`, `and`, `or`, `is not None`, etc.

### Manual Steps

Pause the chain for manual actions (e.g. filling a form in a browser):

```yaml
- name: complete-registration
  manual: true
  instruction: "Open the link above, fill the form, then press Enter here"
  print_ref:
    - "generate-link.link"
```

#### Using responses and links in the instruction

The `instruction` text can use `${step.key}` references, which are filled in from earlier responses when the step runs, and links:

```yaml
- name: check-lead
  manual: true
  instruction: |
    Hello ${create-lead.leadId}, open https://portal.example.com/leads/${create-lead.leadId}
    and confirm the documents look right.
```

- A reference that can't be filled in yet (the step hasn't run, or the key doesn't exist) is left as written, and the popup adds a "Not filled in yet" note listing it. The step still runs.
- In the web UI, `http://` and `https://` links in the instruction are clickable and open in a new tab. A full stop, comma or closing bracket at the end of a link is not part of it.
- In the terminal, long lines wrap, and a long link is kept whole (it may extend past the box edge) so you can copy it.

#### Asking for a value (inputs)

A manual step can ask for values, such as an OTP, and later steps use them like a response field. Add `inputs` to the step:

```yaml
- name: enter-otp
  manual: true
  instruction: "Check the SMS and enter the OTP"
  inputs:
    - otp                    # short form: just the key
    - key: pin
      label: Account PIN     # shown next to the box (default: the key)
      secret: true           # hide the value while typing
      required: false        # default is true
      default: "0000"        # used when left empty

- name: verify-otp
  url: "https://api.example.com/verify?otp=${enter-otp.otp}"
  method: POST
  payload:
    otp: "${enter-otp.otp}"
```

- Values are saved under the step's name, so `${enter-otp.otp}` works in URLs, headers, payloads, conditions and `print_ref`.
- Keys use letters, digits, `_` or `-` (no dots or spaces). Required inputs must be filled before the step can continue.
- In the web UI the popup shows one box per input (masked when `secret: true`) and the button changes to **Submit & Continue**. In the terminal you are prompted for each input; secret ones use a hidden prompt.
- Values are kept in memory for the run. They are not written to the results file, the UI run status or the logs.
- `inputs` is only valid on manual steps. In the UI, the step drawer has an **Inputs** editor for manual steps (key, label, secret).

### Browser Steps & Recording (Playwright)

Playwright is installed with `api-chain-runner`. Chromium is downloaded the first time you run or record a browser step (or install it ahead with `python -m playwright install chromium`). Use `type: browser` to automate web UIs (internal dashboards, consent screens, forms) inside any API chain:

```yaml
- name: complete-consent
  type: browser
  url: "${aa-session-link.redirectionURL}"
  headless: false
  storage_state: ".auth/dashboard.json"
  fallback_to_manual: true
  actions:
    - fill: { selector: "#mobile", value: "${ENV:TEST_MOBILE}" }
    - click: "button[type='submit']"
    - wait_for: { url_contains: "/redirect", timeout: 30 }
  extract:
    ref_id: { from: "text", selector: ".ref-id" }
```

- **Supported `actions`:** `goto`, `click`, `dblclick`, `fill`, `select`, `check`, `uncheck`, `press`, `ask`, `open_tab`, `switch_tab`, `close_tab`, `upload`, `download`, `wait_for` (`selector`, `url_contains`, or `ms`), `screenshot`, and the assertions below.
- **Supported `extract` (`from`):** `text`, `value`, `attr` (plus `attr:` name), `url`, and `title`.
- **Record clicks & fills automatically:** In the Web UI, click **Record Browser** on the Dashboard (or, inside a flow, **+** then **Record Browser** under Step type), or run `python -m api_chain_runner record <url> -o flow.yaml` from the CLI — close the recorder window when done to save the YAML `browser` step.

**OTPs and other values only you know:** use `ask`. The browser stays open at that point, you are asked in a web UI popup (or in the terminal), and what you enter is typed into the page. It works with a hidden browser too, and the value is not saved or logged.

```yaml
- click: "button#send-otp"
- ask: { selector: "#otp", label: "OTP" }   # add secret: true to hide what you type
- click: "button#verify"
```

For one box per digit, give the first box as the `selector`. The recorder doesn't create `ask`: in the step drawer, change the recorded OTP row to **Ask me for a value**.

**Tabs and popups:** they are recorded and replayed. Tabs are numbered in the order they open, starting at 1: `switch_tab: 2` waits for the second tab and continues there, `open_tab: <url>` opens one, and `close_tab: 2` closes it.

**Iframes, uploads and downloads:** all three are recorded and replayed.
- Elements inside an iframe have `internal:control=enter-frame` in their selector: `iframe[title="Pay"] >> internal:control=enter-frame >> #card`.
- `upload: {selector, file}` needs the file's path, relative to the folder you run from or absolute. The recorder only sees the file name, so fill in the path afterwards.
- `download: <selector>` clicks and saves the file in `downloads/` (or `{selector, path}`). Later steps can use `${<step_name>.download_path}`.

**Manual fallback values:** if later steps use a value from `extract`, add `inputs` with the same key to the browser step. With `fallback_to_manual: true`, you are asked for it when the automation fails.

**Assertions:** check the page with `expect_visible: <selector>`, `expect_checked: <selector>`, `expect_text: {selector, contains}` (or `equals`) and `expect_value: {selector, value}`. The recorder's Assert buttons save these. A failed assertion fails the step.

**Editing and debugging in the web UI:** click a browser step to edit its settings and actions (add, remove, reorder). While it runs, a panel lists each action and marks the one that failed; the error names it by the same number.

**Click position:** a click goes to the centre of the element. To click elsewhere, such as the backdrop around a pop-up window, give a position in pixels from the element's top-left corner: `click: {selector: .backdrop, position: {x: 10, y: 10}}`. The recorder usually doesn't capture this, so add it in the step drawer or the YAML.

**What recording saves**

- Values typed into password, OTP, PIN, CVV, token or API key fields are not saved. The step gets a `${ENV:<STEP_NAME>_SECRET}` placeholder; add that variable to your `.env`. Detection goes by the field's label or selector, so check the YAML before you commit it.
- The storage state file holds login cookies. Keep it out of git (for example add `.auth/` to `.gitignore`).
- Keyboard or mouse actions outside an element can't be replayed yet. The recorder then saves nothing and says which interaction it was.
- A step is appended to an existing flow without rewriting the rest of the file. A file without a `chain` list is left unchanged.

### Pause / Resume

Press `p` to pause between steps, `r` or `Enter` to resume, `Ctrl+C` to abort.

### Test Cases

Run the same flow several times with different payload or query values, and grade each outcome. Put a cases file next to the flow (`orders.yaml` + `orders.cases.yaml`):

```yaml
setup: [auth, create-lead]        # optional: the first steps of the flow; they run once and are shared by every case
cases:
  - id: TC-01
    title: Genuine upload accepted
    type: positive
    step: upload-doc              # the step this case is about (the one that is graded)
    expect:
      status: [200]
      body:
        - {key_path: status, operator: equals, value: success}

  - id: TC-02
    title: Other doc type is rejected
    type: negative
    step: upload-doc
    changes:                      # only what differs from the source flow
      upload-doc:
        query:   {docType: PAN}
        payload: {owner.name: Jane, items.0.qty: 3}
        files:   {file: doc_file/other.xml}
        headers: {Authorization: "Bearer wrong"}
    expect:
      status: [400]
      body:
        - {key_path: message, operator: contains, value: invalid}
```

- **`changes`** edit the steps for that case only, and the flow file is never modified. `query` replaces the value of existing params (every occurrence), `payload` uses dotted paths (`owner.name`, `items.0.qty`; the last key may be new), `files` replaces the file for a field, and `headers` sets or replaces a header. A typo (unknown step, missing query param or payload path) stops with a clear message before anything is sent.
- **`expect`** checks the final response of `step`: `status` (a code or a list) and `body` checks that use the same operators as `condition` (`equals`, `contains`, `is_null` and so on). Each case ends as `PASS`, `FAIL`, `NOT_RUN` (the step never ran), `ERROR`, or `DONE` (no expectations).
- **`steps`** (optional) limits a case to those steps after the setup.
- Every selected case runs the flow on its own after the shared setup, so each one creates its own data (its own `leadId`, for example). A case without `changes` simply runs the flow unchanged. The `setup` steps are the only thing shared. Other keys (`code_ref`, `notes`, `verified`, ...) are kept and ignored.
- **Shared setup.** `setup` steps run once and every case starts from their responses, so `auth` and `create-lead` are not repeated. Setup must be the first steps of the flow, and a case cannot change a setup step. If setup fails, no case runs.
- **Parallel.** Selected cases all run at the same time, with no limit. Use the **Parallel** box (or `--parallel N`) to run at most N at once; `1` runs them one after another. Each case has its own response store, so cases never share values. Manual steps stop every case: each one waits for you separately.
- **Nothing selected runs the source flow**, exactly as before.
- **An empty cases file is fine.** A file with no content, only comments, `cases:` or `cases: []` simply has no cases yet. Deleting the last case leaves such a file, and you can add cases to it again.

```bash
api-chain-runner orders.yaml --cases orders.cases.yaml --case TC-01,TC-02   # chosen cases
api-chain-runner orders.yaml --cases orders.cases.yaml --all-cases --parallel 2
api-chain-runner orders.yaml --cases orders.cases.yaml --all-cases --source  # plus the unchanged flow
```

The results CSV gets two leading columns, **`case`** and **`changes`** (for example `upload-doc.query.docType: CURRENT_ADDRESS_PROOF → PAN`), so every row says which case it belongs to and what that case changed (`setup` and `source` label the shared setup and the unchanged flow). Header values are never written out. A second file, `<output>_cases_summary.csv`, has one row per case: result, reason, expected, actual, changes. The command exits with 1 if any case fails, errors or does not run.

**Test cases page.** Open **Test cases** in a flow's sidebar (above Documentation), The page is a table: one row per test case and one column per step. A **Results** panel below it shows every response of the last run.
- **Add test case** adds a row. Click any cell to open the side panel for that case and step. **Changes** lists the step's query params, payload fields (nested ones as `owner.name`), files and headers with the flow's value greyed out; type a value to send instead, for that case only. One case can change as many steps as you like. Numbers and booleans keep the type of the flow's value. Turn on **Edit as JSON** to see and edit the step's whole request (query, payload, files, headers) as one JSON document instead: every value that differs from the flow becomes a change for that case, values keep the JSON type you type, and removing a key does not remove it from the request (set it to `null`).
- **Check** turns on the check for that step: expected status (`200` or `400, 422`) and body checks that work like a step's Conditions. A case is checked on one step; turning the check on in another cell moves it there. A case with no check still runs and reports **Ran**.
- **Run only some steps.** Hold Ctrl/Cmd and click cells, or drag a box over several, to pick the steps to run; Ctrl/Cmd + click a step's header picks it for every case. A picked case runs only those steps after the shared setup (the rest show `not in case`), and ticked cases with nothing picked run every step. The picks are for that run only and are never written to the cases file. A note warns when a picked step reads a value from a step that is not picked, or when the case's check is on a step that is not picked. Esc clears the picks.
- **Value types in checks.** Text, whole numbers, decimals and `true` / `false` all work with every operator. `equals` and `not_equals` match text as written and numbers by value (`200` matches `"200"`, and `1.0` equals `1`); a boolean matches `true`, `True` or `TRUE`, and `false` the same way. `contains`, `starts_with` and `ends_with` search a number as text (`500` contains `5`, and a list of numbers contains `5` when one item is 5). `>` `>=` `<` `<=` compare numbers by value, text that is plainly a number (`"10"`) by value too, and any other text letter by letter, which suits dates like `2024-02-01`. `null` needs `is_null` / `is_not_null`. After a run, a note under each check shows the value its key path returned and its type, and warns only when an operator would not do what it looks like (the same note appears under a step's Conditions on the flow page). In a response, text has quotes and numbers do not. Numbers you type in an Expected Value are saved as numbers (`value: 1`, `value: 1.5`), and anything in quotes is saved as text (`'1'` gives `value: '1'`). Words, `true` and `false` stay text. The runner reads every expected value as text, so this only changes how the YAML looks. An existing text value that looks like a number is shown in quotes so saving it again keeps it as text.
- Cells show what they change as chips, and the checked cell shows a target and what it expects. Columns of the **Shared setup** steps (set at the top) and manual steps are hatched and cannot be changed.
- Tick the rows to run (tick one case, then Shift + click another to tick every case between them) and press **Run N cases**. Each ticked case is its own run, so N cases give N separate runs (and N separate leads, orders and so on). Only the **Shared setup** steps run once and are shared, so keep that to things like auth. Unsaved edits are saved first. **Save** (or Ctrl/Cmd + S) writes `<flow>.cases.yaml`; only the cases you touched are rewritten, so comments and keys like `code_ref` stay. A mistake, such as a query param the step does not have, is reported and nothing is written. Deleting a case can be undone until you save.
- While cases run, every cell shows that step's live result for its case (status code and time, coloured green, orange or red), the case's left edge turns green or red, and the Results panel under the table collects every response. Click a block to jump to that case, or a count (Pass, Fail, ...) to show only those cases.
- The **Results** panel under the table has the same shape: one row per case (with its Pass or Fail and the reason), one column per step, and in each cell the status code, the time and a one-line preview of the response. Click a cell to read the full response in the side panel, with the verdict for the checked step, and click any value in it to add it as a check. **Wrap text** shows more of each preview and **Responses CSV** downloads every response.
- A manual step asks for you in a popup that names the case; **Later** leaves it waiting and the table shows **Your turn** in that cell.
- The top of the **Results** panel has one block per case and outcome filters (Pass, Fail, ...). Its buttons are **Re-run failed** (only the cases that did not pass), **View on chart** (the flow page with that run's cases as tabs on the canvas), **Summary CSV** and **Responses CSV** (both carry the `case` and `changes` columns). Hover a step in the results that failed (a timeout, a connection error or an unexpected status) in a case that did not pass, and a **Retry** button appears. It runs that step again and carries on with the steps after it, keeping the earlier steps' responses, and the case is graded again when it finishes. Pause, resume and stop apply to every case. The last run comes back if you reload the page.

### Web UI in detail

API Chain Runner includes a built-in web dashboard for visualizing, editing, and running your chains from the browser.

```bash
# Launch the UI (scans current directory for YAML flows)
api-chain-runner --ui

# Point to a specific flow directory
api-chain-runner --ui flow/

# Custom port
api-chain-runner --ui flow/ --port 8080
```

This opens a local web server at `http://127.0.0.1:5656` with:

- **Dashboard** — a Drive-style view of your YAML chain files: click through folders, see files that sit outside any folder, and use the search bar (press `/`) to find a flow in any folder
- **Sidebar** — the logo, then Overview (Dashboard, Requests, Batch), Help (Guide) and the current flow's pages and steps, with Environment and the theme toggle at the bottom. The button next to the logo (or `Shift + Cmd/Ctrl + S`) collapses it to a strip of icons; hover the logo to expand it again, and hover an icon to see its name
- **Flow Visualization** — vertical flowchart with method badges, connector arrows, and status indicators
- **Run from UI** — execute flows live with real-time pass/fail status and color-coded HTTP status codes
- **Step Responses** — response table with status, duration, and resizable response body preview
- **Step Editor** — click any step to edit URL, headers, payload directly and save back to the YAML file
- **Test Cases** — run the same flow with different payload / query / file values, several at once, with a shared setup and PASS/FAIL grading; CSVs say which case and change every row belongs to
- **Run Selected Steps** — Ctrl/Cmd+click steps, or hold Ctrl/Cmd and drag a box over several, to run only those; a popup asks for the payload, query-param and file values, with the keys filled in for you
- **Retry Failed Steps** — when a stop-on-fail step fails, a Retry button re-runs it and continues the chain with the existing context
- **Add Step on Hover** — hover any step card to insert a new step right after it (API request or manual step)
- **Step List in the Sidebar** — every step of the open flow is listed with its method; click one to jump to it and open the request panel
- **Request Panel** — a Postman-style window that sends just one step: edit the method, URL, params, headers and body (JSON, form-data with file uploads, or urlencoded), then see the response with highlighted JSON, status, time, size and headers
- **Stop a Run** — a **Stop** button ends the run at the current step (even mid-polling or on a manual step) and shows the report of everything that ran so far, ready to export
- **Live Print Keys** — while a polling step is running, its `print_keys` appear next to the step and refresh after every polling attempt
- **Environment Variables Editor** — an **Environment** button at the bottom of the sidebar opens a popup to view, add, edit and delete the variables in your `.env` file
- **Help Button and Guided Tour** — a **?** button at the bottom right of every page (it glows once on your first visit) opens a short About popup with the creator (Sambit Saha), a GitHub star link and a LinkedIn contact link. **Guided tour** spotlights every button on the current page and explains it, and on a flow page it opens the step drawer and the request panel to explain their buttons too
- **Guide Page** — `/about` is a short built-in guide: quick start, YAML basics, step options, and what each dashboard and flow-page control does
- **API or Manual Steps** — the Add Step drawer lets you pick an API request or a manual step
- **Requests Page** — a separate Postman-style space (sidebar → **Requests**) for testing single APIs, saved in collections on your computer (`~/.api_chain_runner/`), with history and form-data file uploads
- **Batch page** — sidebar → **Batch** (`/batch`) lists every flow with a checkbox: tick some (or **Select failed**), choose how many run at once (All, 1, 3 or 5) and press **Run selected**. Each row shows its progress and how many steps failed; manual steps open the same popup as a normal run, and the runs keep going if you open a flow and come back
- **Glass Design** — translucent glass panels over a soft blue background, tuned for both light and dark mode
- **Full YAML Editor** — edit the raw YAML with save support
- **Create New Flows** — create new chains from the dashboard with name, folder, and initial steps
- **Dark / Light Mode** — toggle themes with persistent preference

#### Retry a failed step

When a step with `continue_on_error: false` (shown as `stop-on-fail`) fails, the chain stops and a **Retry** button appears beside that step. This covers HTTP errors and any other failure, such as an unresolved `${...}` reference. Clicking it re-runs only that step and then carries on with the rest of the chain, using the responses already collected, so earlier steps are not repeated. If the retry fails again, the button reappears.

- The retry reuses the step definitions loaded when the run started. If you edit the YAML after a failure, click **Run Chain** again to pick up the change.
- Starting a new run discards the retry option of the previous one. The server keeps the 10 most recent failed runs.

#### Add a step anywhere

Hover over a step card and an **Add Step** button appears below it. Clicking it opens the new-step drawer and inserts the step directly after that card. At the top of the drawer, **Step type** lets you choose an **API request**, a **Manual step** or **Record Browser**. The first two switch the form and keep the name you typed; Record Browser opens the recorder and saves the recorded step at that position. A manual step needs an instruction. The first card also shows a button above it, to insert at the start.

#### Run only selected steps

Ctrl/Cmd+click one or more step cards to select them, or hold Ctrl/Cmd and drag a box over several cards on the empty canvas. A numbered badge shows the run order, and the Run button changes to **Run Selected (N)**. Click **Clear selection** or press `Esc` to deselect. A plain click still opens the step drawer.

Clicking **Run Selected** opens a popup listing each selected step's **query params** (read from the `?a=b` part of the URL), **payload** keys (nested objects and lists included) and **files**. The keys fill in automatically and each value starts as the one in the YAML. Change only the values you need.

- Values apply to this run only. The YAML file is never changed.
- Typed values keep the original type: a number stays a number, and booleans use a true/false dropdown.
- A value that references a step you did not select (for example `${login.token}`) is highlighted, because that step will not run. Enter a value to use instead.
- Unselected steps are shown as skipped ("Not selected") and are not counted as failures.
- A selected step whose `condition` points at a step that has not run is executed rather than silently skipped. Full runs keep the existing skip behaviour.
- If the popup has nothing to fill in (no query params or payload), the steps run immediately.
- Steps that upload files (`files:`) list each file under **Files**. Type a different path on your machine, or click **Choose file** to pick one in the browser; a picked file is uploaded with the run and removed afterwards, and it also applies if you retry a failed step.
- Headers are not editable in the popup.

#### Send a single step (request panel)

Click a step in the sidebar's **Steps** list to open a Postman-style request panel for that step. It sends exactly one request, so polling, retries, delays and conditions are ignored. Nothing is written to the YAML; use **Edit step** in the panel header to change the saved step.

- **Request bar:** method dropdown, URL, and **Send** (also `Ctrl/Cmd + Enter` from anywhere in the panel).
- **Params:** the query string as editable rows, kept in sync with the URL in both directions. Untick a row to leave it out without deleting it.
- **Headers:** editable rows with the same on/off checkbox.
- **Body:** choose **None**, **JSON** (with a live validity check and **Beautify**), **Form-data** or **x-www-form-urlencoded**.
  - In **Form-data**, each row is **Text** or **File**. A file row takes a path on your machine, or use **Choose file** to pick one in the browser.
  - Content-Type is set automatically for form bodies, so any `Content-Type` header is ignored.
  - Steps that already use `files:` open in Form-data with their files filled in.
  - If two form fields share a name, only the last one is sent.
- **Response:** a status chip (for example `200 OK`), time and size, a syntax-highlighted body with Wrap and Copy, and a Headers tab (click a row to copy a value). Connection errors appear as an error card.
- **Copy cURL:** copies the request as a ready-to-run cURL command, including `-F` parts for form-data.
- **Resizable:** drag the divider between the request and the response.
- `${ENV:NAME}` placeholders are substituted before sending. `${step.key}` references resolve from the last run of the flow, or from earlier sends in the panel. If one can't be resolved, the panel says so instead of sending, so run the chain first or type a literal value.
- Unique fields (for example email or PAN) are regenerated on every send.

#### Environment variables editor

The **Environment** button at the bottom of the sidebar opens a popup for your `.env` file. It is available on every page.

- Values are hidden by default. Use the eye on a row (or **Show values**) to reveal them, and the copy button to copy one.
- Filter by name, add a variable, edit any name or value, or remove one. Names must use letters, digits and `_` and not start with a digit; duplicates and line breaks in values are flagged and block saving.
- The popup edits the first existing `.env` the runner would load: the flow folder, then its parent, then the current working directory. If more than one exists, a dropdown lets you choose. If none exists, saving creates one in the flow folder with owner-only permissions.
- Comments, blank lines and values you did not change are kept exactly as written.
- Saved values apply to this server straight away, so the next run uses them without a restart. A run that is already in progress is not affected.
- Use any variable in a flow as `${ENV:NAME}`.

#### Network: IPv4 first (CLI and UI)

Connections try IPv4 first and fall back to the normal lookup only if a host has no IPv4 address. On networks that publish IPv6 addresses but cannot route them, this avoids waiting for the connect timeout on each IPv6 address (which could take 90 seconds or more). Set `API_CHAIN_RUNNER_IPV6_FIRST=1` to turn this off.

No extra setup needed — the UI is included in the package.

## Step Fields Reference

| Field | Required | Type | Description |
|-------|----------|------|-------------|
| `name` | Yes | string | Unique step identifier |
| `url` | No* | string | Request URL (supports `${step.key}` references) — *required unless the step is `manual` or `type: browser` |
| `method` | No* | string | HTTP method (`GET`, `POST`, `PUT`, `DELETE`, `PATCH`, `HEAD`, `OPTIONS`) — *required unless the step is `manual` or `type: browser` |
| `headers` | No | dict | Request headers |
| `payload` | No | dict | JSON request body |
| `files` | No | dict | File uploads (`field: path`) |
| `unique_fields` | No | dict | Auto-generate unique values (`path: type`) |
| `polling` | No | object | Retry until response matches expected value |
| `delay` | No | int | Seconds to wait before this step |
| `print_keys` | No | list | Response keys to print to console |
| `manual` | No | bool | Manual checkpoint step |
| `instruction` | No* | string | Instructions for manual steps — *required if `manual: true` |
| `type` | No | string | `browser` makes this a [browser step](#browser-steps--recording-playwright) |
| `actions` | No | list | Browser steps: what to do on the page, in order |
| `extract` | No | dict | Browser steps: values to read from the page, saved as `${step.key}` |
| `headless` | No | bool | Browser steps: hide the window (default `true`; recorded steps set `false`) |
| `storage_state` | No | string | Browser steps: file that saves and reuses the login session |
| `fallback_to_manual` | No | bool | Browser steps: if the automation fails, continue as a manual step |
| `timeout` | No | number | Seconds allowed per request, or per browser action (default `30`) |
| `print_ref` | No | list | References to print from previous steps |
| `inputs` | No | list | Manual steps, and browser steps with `fallback_to_manual`: values to ask for (e.g. an OTP), saved as `${step.key}` |
| `condition` | No | object/list | Conditional execution (single or multiple) |
| `continue_on_error` | No | bool | Stop chain on failure if `false` |
| `retry` | No | object/bool | Retry configuration for transient failures |
| `eval_keys` | No | dict | Extract response values into named variables |
| `eval_condition` | No | string | Python expression to evaluate using `eval_keys` |
| `success_message` | No | string | Message printed when `eval_condition` is true |
| `failure_message` | No | string | Message printed when `eval_condition` is false |

## Output

Results are logged to CSV or Excel with timestamps, including full request/response details for each step.

```
============================================================
  Running chain: my_chain (3 steps)
============================================================

[1/3] ▶ auth (POST https://api.example.com/login)
         ✅ Passed — HTTP 200 (342ms)
[2/3] ▶ create-lead (POST https://api.example.com/lead)
         ✅ Passed — HTTP 200 (1205ms)
[3/3] ▶ check-status (GET https://api.example.com/status)
         ✅ Passed — HTTP 200 (89ms)

============================================================
  Done: 3 passed, 0 failed out of 3 steps
  Results saved to: my_chain_results.csv
============================================================
```

## Requirements

- Python 3.10+

All dependencies (`requests`, `pyyaml`, `openpyxl`, `flask`) are installed automatically.

## License

MIT

## Contributing

Bug reports, ideas and pull requests are welcome in [GitHub Issues](https://github.com/sambitos23/api-chain-runner/issues). To work on it locally:

```bash
git clone https://github.com/sambitos23/api-chain-runner.git
cd api-chain-runner
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[test]"
pytest
```

If API Chain Runner saves you a few clicks, a ⭐ on [GitHub](https://github.com/sambitos23/api-chain-runner) helps other people find it.

---

<p align="center">
  Made by <a href="https://github.com/sambitos23">Sambit Saha</a> ·
  <a href="https://api-chain-runner.vercel.app/">Website</a> ·
  <a href="https://pypi.org/project/api-chain-runner/">PyPI</a> ·
  <a href="https://www.linkedin.com/in/sambit-saha/">LinkedIn</a> ·
  MIT licence
</p>

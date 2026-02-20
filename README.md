# Guided Component Architect

> Transform natural language descriptions into design-system-compliant Angular components through an automated **Generate → Validate → Repair** agentic loop.

---

## What It Does

You describe a UI component in plain English. The system generates a complete Angular component — TypeScript class, HTML template, and Tailwind styles — that strictly adheres to your design system. If the first output violates any design token rule, it automatically corrects itself before returning the result.

```
"A login card with a glassmorphism effect"
          │
          ▼
  ┌───────────────────┐
  │   LLM Generator   │  ← Gemini 2.5 Flash + Design System context
  └─────────┬─────────┘
            │  Structured JSON output
            ▼
  ┌───────────────────┐
  │    Validator      │  ← 8 compliance checks against design-system.json
  └─────────┬─────────┘
            │
      ┌─────┴──────┐
      │            │
    PASS         FAIL ──► Correction prompt (up to 2 retries)
      │            │              │
      │            └──────────────┘
      ▼
  Final Angular Component
```

---

## Project Structure

```
.
├── main.py              # FastAPI app, agentic loop, prompt engineering
├── validator.py         # ComponentValidator — 8-rule compliance engine
├── design-system.json   # Single source of truth: tokens, mappings, constraints
├── .env                 # GOOGLE_API_KEY (not committed)
└── README.md
```

---

## Agentic Loop Architecture

The core pipeline lives in `run_agentic_loop()` inside `main.py`. It runs for at most `MAX_TOTAL_CALLS` (= 3) LLM invocations.

### Attempt 0 — Initial Generation

The LLM receives a system prompt containing:

- All design tokens (colors, spacing, radius, shadows, typography)
- Tailwind class mappings (`bg-[#6366f1]`, `rounded-[8px]`, etc.)
- Reference component patterns (button, card, input, modal, navbar)
- Explicit constraints (disallowed colors, disallowed radius utilities)
- A complete few-shot example of a valid component
- Strict output format rules: raw JSON only, no markdown, no prose

The model must return a JSON object conforming to this schema:

```json
{
  "component_name": "LoginCardComponent",
  "selector":       "app-login-card",
  "typescript_code": "...",
  "template":        "...",
  "styles":          []
}
```

### Parse & Structural Validation

Before any design-token checks, the raw output goes through:

1. **Fence stripping** — markdown backtick wrappers the model sometimes emits are removed
2. **JSON parsing** — `json.JSONDecodeError` is caught; the exact character position and message are forwarded into the correction prompt
3. **Pydantic validation** — field-level schema errors (missing keys, wrong types) are caught and forwarded with field names

This means the correction prompt always tells the model *exactly* what was wrong, not just "invalid JSON."

### Design Token Validation

`ComponentValidator.validate()` runs 8 sequential checks on the concatenated component code:

| # | Check | Method |
|---|---|---|
| 1 | Hex colors outside the token palette | Regex `#[0-9a-fA-F]{6}` → set difference against allowed palette |
| 2 | Disallowed color words (`red`, `blue`, etc.) | Word-boundary regex derived from `constraints.disallowed_colors` |
| 3 | Disallowed radius utilities (`rounded-full`, `rounded-xl`) | Word-boundary regex derived from `constraints.disallowed_radius` |
| 4 | Arbitrary pixel values (`p-[99px]`) | Regex `\[\d+px\]` — design-system px values are whitelisted |
| 5 | Disallowed Tailwind color prefixes (`bg-red-*`, `text-blue-*`) | Derived automatically from `disallowed_colors` × Tailwind utility prefixes |
| 6 | Semantic class whitelist | Cross-references `tailwind_mapping` + component definitions |
| 7 | Tailwind presence | Confirms at least one `class="..."` or `[class]="..."` attribute exists |
| 8 | Syntax balance | Bracket `{}` and parenthesis `()` counts match |

Every error message includes the specific violation **and** the list of allowed alternatives — this detail is what makes the self-correction step effective.

### Attempts 1–2 — Targeted Self-Correction

If validation fails and retries remain, a correction prompt is built containing:

- The original user request
- The complete list of validation errors with allowed token references
- The full allowed token map (colors, spacing, radius, shadows, Tailwind classes)
- A reminder of the strict output format

The model is re-invoked. The loop exits immediately on the first passing attempt. After 3 total attempts the best available output is returned alongside the validation errors for debugging.

### Final Response

**On success:**
```json
{
  "component": {
    "component_name": "LoginCardComponent",
    "selector": "app-login-card",
    "typescript_code": "...",
    "template": "...",
    "styles": []
  },
  "validation": { "is_valid": true, "errors": [] },
  "attempts": 2,
  "retry_attempted": true
}
```

**On failure (all attempts exhausted):**
```json
{
  "error": "Failed to generate a valid component after 3 attempt(s).",
  "validation": { "is_valid": false, "errors": ["..."] },
  "attempts": 3,
  "retry_attempted": true,
  "raw_output": "..."
}
```

---

## Design System

All rules live in `design-system.json`. Both the prompt builder and the validator read from this file at startup — no code changes are needed to update the design system.

### Color Tokens

| Token | Value |
|---|---|
| primary | `#6366f1` |
| secondary | `#0f172a` |
| background | `#f8fafc` |
| surface | `#ffffff` |
| glass | `rgba(255,255,255,0.15)` |
| border | `#e2e8f0` |
| text-primary | `#0f172a` |
| text-muted | `#64748b` |

### Spacing Tokens

| Token | Value |
|---|---|
| xs | 4px |
| sm | 8px |
| md | 16px |
| lg | 24px |
| xl | 32px |

### Border Radius Tokens

| Token | Value |
|---|---|
| sm | 4px |
| md | 8px |
| lg | 16px |

### Constraints

- **Disallowed colors:** `red`, `blue`, `green`, `yellow`, `#ff0000`, `#0000ff`
- **Disallowed radius utilities:** `rounded-full`, `rounded-xl`
- **Required framework:** TailwindCSS only

---

## Setup

### 1. Install dependencies

```bash
pip install fastapi uvicorn python-dotenv langchain-google-genai pydantic
```

### 2. Configure API key

Create a `.env` file in the project root:

```env
GOOGLE_API_KEY=your_google_api_key_here
```

### 3. Start the server

```bash
python main.py
# Server running at http://127.0.0.1:8000
```

---

## API Reference

### `POST /api/generate`

Generates a design-system-compliant Angular component from a natural language description.

**Request body:**
```json
{ "content": "Your component description" }
```

**Example:**
```bash
curl -X POST http://127.0.0.1:8000/api/generate \
  -H "Content-Type: application/json" \
  -d '{"content": "A login card with email and password inputs and a primary submit button"}'
```

**Example prompts that work well:**
```
"A navbar with a logo on the left and navigation links on the right"
"A modal dialog for confirming a destructive action"
"A glassmorphism profile card with avatar and stats"
"A form with three text inputs and an outline cancel button"
"A dashboard card showing a metric with a trend indicator"

```

**Test Case Output from FastApi endpoint— Navbar Generation**

```
Request:

curl -X POST http://127.0.0.1:8000/api/generate \
  -H "Content-Type: application/json" \
  -d '{"content": "Create a navigation bar with a brand name on the left and links on the right."}'

```

Response (HTTP 200):

```
{
  "component": {
    "component_name": "NavbarComponent",
    "selector": "app-navbar",
    "typescript_code": "import { Component } from '@angular/core';\n\n@Component({\n  selector: 'app-navbar',\n  templateUrl: './navbar.component.html'\n})\nexport class NavbarComponent {}",
    "template": "<nav class=\"w-full px-6 py-4 flex justify-between items-center bg-white shadow-[0_4px_20px_rgba(0,0,0,0.08)]\">\n  <div class=\"text-[#0f172a] font-semibold\">Brand Name</div>\n  <div class=\"flex space-x-4\">\n    <a href=\"#\" class=\"text-[#0f172a] font-medium hover:text-[#6366f1]\">Home</a>\n    <a href=\"#\" class=\"text-[#0f172a] font-medium hover:text-[#6366f1]\">About</a>\n    <a href=\"#\" class=\"text-[#0f172a] font-medium hover:text-[#6366f1]\">Contact</a>\n  </div>\n</nav>",
    "styles": []
  },
  "validation": {
    "is_valid": true,
    "errors": []
  },
  "attempts": 2,
  "retry_attempted": true
}

```

## Key Design Decisions

**Single source of truth.** `design-system.json` drives both the LLM prompt and the validator. Adding a new disallowed color requires editing one file — the validator automatically derives all Tailwind prefix checks from it at init time. There is no parallel hardcoded list.

**Regex over a critic LLM.** Design token compliance is a well-bounded problem: specific hex values, specific class names, specific pixel patterns. Regex is deterministic, zero-latency between calls, and easier to audit than a secondary LLM critic that could itself hallucinate valid-looking but wrong corrections.

**Error detail in correction prompts.** The correction prompt passes not just what failed but what to use instead (the full allowed token list). This is the difference between the model guessing at a fix and knowing exactly what substitution to make.

**JSON fence stripping.** LLMs routinely wrap JSON in markdown fences despite explicit instructions. Stripping these before parsing avoids burning a retry on a formatting issue rather than a logic failure.

**Whitelisted design-system pixel values.** `rounded-[8px]` is valid because `8px` is an explicit border-radius token. The arbitrary-px check only flags pixel values not present in any design-system token — so valid token-derived classes are never incorrectly rejected.

**Informative error forwarding.** `json.JSONDecodeError` exposes the exact character position of the syntax error. Pydantic's `ValidationError` exposes field-level failures. Both are extracted and injected into the correction prompt so the model can fix precisely what broke rather than regenerating blindly.

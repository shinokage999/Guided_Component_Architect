from dotenv import load_dotenv
import json
import logging
import re
import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel, ValidationError
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import SystemMessage, HumanMessage

from validator import ComponentValidator

# ── Logging ──────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger(__name__)

load_dotenv()

app = FastAPI()

MAX_RETRIES = 2          # correction attempts after the initial generation
MAX_TOTAL_CALLS = MAX_RETRIES + 1   # 3 LLM calls total

# ── Design System ─────────────────────────────────────────────────────────────

with open("design-system.json", "r") as f:
    DESIGN_SYSTEM = json.load(f)

# ── LLM ──────────────────────────────────────────────────────────────────────

model = ChatGoogleGenerativeAI(
    model="gemini-2.5-flash",
    temperature=0.2,
)

# ── Validator ─────────────────────────────────────────────────────────────────

validator = ComponentValidator(DESIGN_SYSTEM)

# ── Schemas ───────────────────────────────────────────────────────────────────

class PromptRequest(BaseModel):
    content: str


class GeneratedComponent(BaseModel):
    component_name: str
    selector: str
    typescript_code: str
    template: str
    styles: list[str]


# ── Prompt builders ───────────────────────────────────────────────────────────

SYSTEM_PROMPT = f"""
You are a strict Angular component generator.

You MUST strictly follow the provided design system.

DESIGN TOKENS:
{json.dumps(DESIGN_SYSTEM["tokens"], indent=2)}

TAILWIND MAPPING (use ONLY these classes for color, radius, and shadow):
{json.dumps(DESIGN_SYSTEM["tailwind_mapping"], indent=2)}

COMPONENT PATTERNS (reference implementations):
{json.dumps(DESIGN_SYSTEM["components"], indent=2)}

CONSTRAINTS:
{json.dumps(DESIGN_SYSTEM["constraints"], indent=2)}

EXAMPLE — a valid primary button component:
{{
  "component_name": "PrimaryButtonComponent",
  "selector": "app-primary-button",
  "typescript_code": "import {{ Component }} from '@angular/core';\\n\\n@Component({{\\n  selector: 'app-primary-button',\\n  templateUrl: './primary-button.component.html'\\n}})\\nexport class PrimaryButtonComponent {{}}",
  "template": "<button class=\\"px-4 py-2 font-medium transition duration-200 bg-[#6366f1] text-white rounded-[8px]\\">Click me</button>",
  "styles": []
}}

OUTPUT FORMAT (MANDATORY — return ONLY this JSON, no markdown, no backticks, no explanation):
{{
  "component_name": "PascalCaseName",
  "selector": "app-selector-name",
  "typescript_code": "Angular class body WITHOUT template",
  "template": "HTML template string only",
  "styles": []
}}

STRICT RULES:
- Return ONLY valid JSON. No markdown fences. No ```json. No prose.
- Use TailwindCSS ONLY.
- Use ONLY hex values defined in the design tokens for colors.
- NEVER use arbitrary pixel spacing like p-[16px] or m-[32px].
- NEVER use colors not defined in tokens (no 'red', 'blue', 'green', etc.).
- NEVER use rounded-full or rounded-xl.
- NEVER invent new utility classes outside the design system mapping.
- If a requested style is not available, substitute with the closest valid token.
""".strip()


def build_correction_prompt(user_request: str, errors: list[str], attempt: int) -> str:
    """Build a targeted repair prompt that includes the exact errors and allowed tokens."""
    return f"""
CORRECTION ATTEMPT {attempt} — The previous component FAILED validation.

Original user request:
{user_request}

Validation errors to fix (ALL must be resolved):
{json.dumps(errors, indent=2)}

Allowed token reference:
  Colors:        {json.dumps(DESIGN_SYSTEM['tokens']['colors'])}
  Spacing:       {json.dumps(DESIGN_SYSTEM['tokens']['spacing'])}
  Border-radius: {json.dumps(DESIGN_SYSTEM['tokens']['border-radius'])}
  Shadows:       {json.dumps(DESIGN_SYSTEM['tokens']['shadow'])}
  Tailwind map:  {json.dumps(DESIGN_SYSTEM['tailwind_mapping'])}

INSTRUCTIONS:
- Fix EVERY error listed above.
- Replace invalid styles with values from the allowed token reference.
- Do NOT introduce new violations.
- Return ONLY valid JSON in the required format. No markdown. No backticks.
""".strip()


# ── Helpers ───────────────────────────────────────────────────────────────────

def strip_json_fences(raw: str) -> str:
    """
    Strip markdown code fences that LLMs sometimes emit despite instructions.
    Handles ```json ... ```, ``` ... ```, and leading/trailing whitespace.
    """
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\s*```$", "", raw)
    return raw.strip()


def parse_and_validate_structure(raw: str) -> tuple[GeneratedComponent | None, list[str]]:
    """
    Parse raw LLM output into a GeneratedComponent.
    Returns (component, errors). On failure, component is None and errors describes why.
    """
    cleaned = strip_json_fences(raw)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        logger.warning("JSON parse failed: %s", exc)
        return None, [
            f"Model output is not valid JSON. Parse error at position {exc.pos}: {exc.msg}. "
            "Return ONLY a raw JSON object — no markdown, no backticks, no explanation."
        ]

    try:
        component = GeneratedComponent(**parsed)
    except ValidationError as exc:
        field_errors = [f"{e['loc']}: {e['msg']}" for e in exc.errors()]
        logger.warning("Pydantic validation failed: %s", field_errors)
        return None, [
            f"JSON structure does not match required schema. Field errors: {field_errors}. "
            "Ensure all required keys are present: component_name, selector, "
            "typescript_code, template, styles."
        ]

    return component, []


def run_agentic_loop(user_request: str) -> dict:
    """
    Core agentic Generate → Validate → Repair loop.

    Flow:
        attempt 0 : initial generation from user request
        attempt 1…MAX_RETRIES : targeted correction from validation errors
    """
    component: GeneratedComponent | None = None
    validation: dict = {"is_valid": False, "errors": []}
    raw_output: str = ""

    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=user_request),
    ]

    for attempt in range(MAX_TOTAL_CALLS):
        attempt_label = "Initial generation" if attempt == 0 else f"Correction attempt {attempt}"
        logger.info("── %s ──", attempt_label)

        response = model.invoke(messages)
        raw_output = response.content
        logger.debug("Raw LLM output (attempt %d):\n%s", attempt, raw_output)

        # ── 1. Parse structure ────────────────────────────────────────────────
        component, struct_errors = parse_and_validate_structure(raw_output)

        if struct_errors:
            validation = {"is_valid": False, "errors": struct_errors}
            logger.warning("Structural errors on attempt %d: %s", attempt, struct_errors)
        else:
            # ── 2. Validate design-token compliance ───────────────────────────
            code_to_validate = (
                component.typescript_code
                + component.template
                + "".join(component.styles)
            )
            validation = validator.validate(code_to_validate)
            logger.info(
                "Design-token validation (attempt %d): is_valid=%s, errors=%d",
                attempt,
                validation["is_valid"],
                len(validation["errors"]),
            )

        # ── 3. Exit if valid ──────────────────────────────────────────────────
        if validation["is_valid"]:
            logger.info("Component passed validation on attempt %d.", attempt)
            return {
                "component": component.model_dump(),
                "validation": validation,
                "attempts": attempt + 1,
                "retry_attempted": attempt > 0,
            }

        # ── 4. Prepare correction prompt if retries remain ────────────────────
        if attempt < MAX_RETRIES:
            logger.info(
                "Validation failed — building correction prompt (attempt %d → %d).",
                attempt,
                attempt + 1,
            )
            correction = build_correction_prompt(
                user_request, validation["errors"], attempt + 1
            )
            # Re-use the same system prompt; swap in the correction as the user turn
            messages = [
                SystemMessage(content=SYSTEM_PROMPT),
                HumanMessage(content=correction),
            ]

    # ── All attempts exhausted ────────────────────────────────────────────────
    logger.error("Component failed validation after %d attempt(s).", MAX_TOTAL_CALLS)
    return {
        "error": f"Failed to generate a valid component after {MAX_TOTAL_CALLS} attempt(s).",
        "validation": validation,
        "attempts": MAX_TOTAL_CALLS,
        "retry_attempted": True,
        "raw_output": raw_output,
    }


# ── Endpoint ──────────────────────────────────────────────────────────────────

@app.post("/api/generate")
async def generate_component(request: PromptRequest):
    logger.info("Received generation request: %s", request.content[:120])
    return run_agentic_loop(request.content)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="info")

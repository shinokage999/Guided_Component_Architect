import re
import json
import logging

logger = logging.getLogger(__name__)


class ComponentValidator:
    def __init__(self, design_system: dict):
        self.design_system = design_system
        tokens = design_system.get("tokens", {})
        constraints = design_system.get("constraints", {})

        # ── Allowed token sets (single source of truth: design-system.json) ──

        self.allowed_hex_colors: set[str] = {
            v.lower()
            for v in tokens.get("colors", {}).values()
            if isinstance(v, str) and v.startswith("#")
        }

        # Build allowed Tailwind class whitelist from tailwind_mapping + components
        self.allowed_tailwind_classes: set[str] = set()
        for tw_value in design_system.get("tailwind_mapping", {}).values():
            for cls in tw_value.split():
                self.allowed_tailwind_classes.add(cls)

        for comp in design_system.get("components", {}).values():
            for value in comp.values():
                if isinstance(value, str):
                    for cls in value.split():
                        self.allowed_tailwind_classes.add(cls)
                elif isinstance(value, dict):
                    for v in value.values():
                        if isinstance(v, str):
                            for cls in v.split():
                                self.allowed_tailwind_classes.add(cls)

        self.allowed_spacing: dict = tokens.get("spacing", {})
        self.allowed_radius: dict = tokens.get("border-radius", {})
        self.allowed_shadows: dict = tokens.get("shadow", {})

        # ── Constraints sourced directly from design-system.json ─────────────

        self.disallowed_color_words: list[str] = constraints.get("disallowed_colors", [])
        self.disallowed_radius_utilities: list[str] = constraints.get("disallowed_radius", [])

        # Derive disallowed Tailwind color prefixes from the disallowed_colors list
        tw_color_utilities = ["bg", "text", "border", "ring", "from", "to", "via"]
        self.disallowed_tw_color_prefixes: list[str] = [
            f"{util}-{color}"
            for color in self.disallowed_color_words
            if not color.startswith("#")   # hex handled by hex check
            for util in tw_color_utilities
        ]

        # ── Compiled regex patterns ───────────────────────────────────────────

        # Collect the exact pixel values that ARE allowed (from design system tokens)
        # e.g. "4px", "8px", "16px", "24px", "32px" from spacing + border-radius
        allowed_px_values: set[str] = set()
        for v in tokens.get("spacing", {}).values():
            if isinstance(v, str) and v.endswith("px"):
                allowed_px_values.add(v[:-2])   # strip 'px', keep the number
        for v in tokens.get("border-radius", {}).values():
            if isinstance(v, str) and v.endswith("px"):
                allowed_px_values.add(v[:-2])
        self._allowed_px_values = allowed_px_values

        self.hex_pattern = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
        # Only flag pixel values NOT defined in the design system tokens
        self.arbitrary_px_pattern = re.compile(r"\[(\d+)px\]")
        # Matches class="...", [class]="...", class='...' — covers Angular bindings
        self.tailwind_class_pattern = re.compile(r'\[?class\]?=["\']([^"\']+)["\']')

    # ─────────────────────────────────────────────────────────────────────────
    # Public API
    # ─────────────────────────────────────────────────────────────────────────

    def validate(self, code: str) -> dict:
        errors: list[str] = []

        errors.extend(self._check_hex_colors(code))
        errors.extend(self._check_disallowed_color_words(code))
        errors.extend(self._check_disallowed_radius(code))
        errors.extend(self._check_arbitrary_px(code))
        errors.extend(self._check_disallowed_tw_color_prefixes(code))
        errors.extend(self._check_tailwind_class_whitelist(code))
        errors.extend(self._check_tailwind_presence(code))
        errors.extend(self._check_syntax_balance(code))

        result = {"is_valid": len(errors) == 0, "errors": errors}
        logger.debug(
            "Validation complete — is_valid=%s, errors=%d",
            result["is_valid"],
            len(errors),
        )
        return result

    # ─────────────────────────────────────────────────────────────────────────
    # Private checks
    # ─────────────────────────────────────────────────────────────────────────

    def _check_hex_colors(self, code: str) -> list[str]:
        """Reject hex colors not in the design token palette."""
        found = {"#" + m.group(1).lower() for m in self.hex_pattern.finditer(code)}
        invalid = sorted(c for c in found if c not in self.allowed_hex_colors)
        if not invalid:
            return []
        return [
            f"Invalid hex color(s) detected: {invalid}\n"
            f"Allowed colors:\n{json.dumps(self.design_system['tokens']['colors'], indent=2)}\n"
            f"Replace each invalid color with one of the allowed hex values above."
        ]

    def _check_disallowed_color_words(self, code: str) -> list[str]:
        """Reject bare disallowed color words and disallowed hex literals."""
        errors = []
        for bad in self.disallowed_color_words:
            if bad.startswith("#"):
                if bad.lower() in code.lower():
                    errors.append(
                        f"Disallowed hex literal '{bad}' detected. "
                        "Use only hex values from the design token palette."
                    )
            else:
                # Word-boundary prevents 'border' from matching 'red' etc.
                if re.search(rf"\b{re.escape(bad)}\b", code, re.IGNORECASE):
                    errors.append(
                        f"Disallowed color word '{bad}' detected. "
                        "Use design system color tokens instead."
                    )
        return errors

    def _check_disallowed_radius(self, code: str) -> list[str]:
        """Reject radius utilities banned by the design system constraints."""
        errors = []
        for bad in self.disallowed_radius_utilities:
            if re.search(rf"\b{re.escape(bad)}\b", code):
                errors.append(
                    f"Disallowed border-radius utility '{bad}' detected.\n"
                    f"Allowed radius tokens:\n{json.dumps(self.allowed_radius, indent=2)}\n"
                    "Use rounded-[4px], rounded-[8px], or rounded-[16px] instead."
                )
        return errors

    def _check_arbitrary_px(self, code: str) -> list[str]:
        """
        Reject arbitrary pixel values like p-[16px] unless the pixel value
        is explicitly defined in the design system spacing or radius tokens.
        e.g. rounded-[8px] is valid because 8px is a design-system radius token.
        """
        errors = []
        found_px = set(self.arbitrary_px_pattern.findall(code))
        truly_arbitrary = sorted(px for px in found_px if px not in self._allowed_px_values)
        for px in truly_arbitrary:
            errors.append(
                f"Arbitrary pixel value '[{px}px]' is not a design system token. "
                f"Use a spacing or radius token instead.\n"
                f"Allowed spacing:\n{json.dumps(self.allowed_spacing, indent=2)}"
            )
        return errors

    def _check_disallowed_tw_color_prefixes(self, code: str) -> list[str]:
        """Reject Tailwind color utilities derived from the disallowed_colors list."""
        errors = []
        for prefix in self.disallowed_tw_color_prefixes:
            # Match prefix followed by '-' (shade) or word boundary
            if re.search(rf"\b{re.escape(prefix)}(-|\b)", code):
                errors.append(
                    f"Disallowed Tailwind utility '{prefix}-*' detected. "
                    "Only use color utilities defined in the design system mapping."
                )
        return errors

    def _check_tailwind_class_whitelist(self, code: str) -> list[str]:
        """
        Whitelist check: flag semantic Tailwind classes (color, radius, shadow)
        not present in the design system's tailwind_mapping or component definitions.
        Layout utilities (flex, grid, w-full, etc.) are intentionally unrestricted.
        """
        # Semantic prefixes that MUST come from the design system
        controlled_prefixes = (
            "bg-", "text-", "border-", "ring-", "shadow-", "rounded-",
            "from-", "to-", "via-",
        )
        used_classes: set[str] = set()
        for match in self.tailwind_class_pattern.finditer(code):
            for cls in match.group(1).split():
                used_classes.add(cls.strip())

        errors = []
        for cls in sorted(used_classes):
            if not any(cls.startswith(p) for p in controlled_prefixes):
                continue  # unrestricted layout/typography utility
            if cls not in self.allowed_tailwind_classes:
                errors.append(
                    f"Tailwind class '{cls}' is not defined in the design system. "
                    "Use only classes from tailwind_mapping or component definitions."
                )
        return errors

    def _check_tailwind_presence(self, code: str) -> list[str]:
        """Ensure the component actually contains Tailwind class attributes."""
        if not self.tailwind_class_pattern.search(code):
            return [
                "No Tailwind class attributes detected (class=\"...\", [class]=\"...\"). "
                "Component must use TailwindCSS utilities."
            ]
        return []

    def _check_syntax_balance(self, code: str) -> list[str]:
        """Basic bracket and parenthesis balance sanity check."""
        errors = []
        open_curly, close_curly = code.count("{"), code.count("}")
        open_paren, close_paren = code.count("("), code.count(")")
        if open_curly != close_curly:
            errors.append(
                f"Mismatched curly brackets: {open_curly} '{{' vs {close_curly} '}}'."
            )
        if open_paren != close_paren:
            errors.append(
                f"Mismatched parentheses: {open_paren} '(' vs {close_paren} ')'."
            )
        return errors

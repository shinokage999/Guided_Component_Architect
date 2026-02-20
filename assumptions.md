Assumptions

The following assumptions were made during development

 * Tailwind CSS is pre-installed in the target Angular project environment.
 * Angular CLI is available for component integration into an existing workspace.
 * A valid Google API Key is provided via a .env file in the project root.
 * The validator and design system files are co-located with the main application script.
 * Python 3.11 or higher is used to support modern type hints and performance.
 * The system handles single requests; synchronous model calls are used for low-volume reliability.
 * Input length is assumed to be reasonable for standard component descriptions.
 * The design system configuration is loaded once at server startup.

Prompt Injection Prevention in Code Generation 
The system manages security and instruction integrity through a three-layered defense strategy.
Structural Separation
User input is strictly isolated within a HumanMessage block. It is never merged directly into the SystemMessage. This hierarchy ensures the model treats the design system constraints as high-authority instructions that cannot be easily overridden by user prose.

Deterministic Post-Generation Validation 
A Python-based regex validator runs on all output. Because this logic exists outside the LLM environment, it cannot be manipulated by clever prompting. If a generated component violates the design system, the validator catches it regardless of the model's intent.

Output Schema Enforcement 
Pydantic ensures all responses adhere to a rigid JSON structure. Any attempt to inject code that results in conversational text, system prompt leaks, or malformed data is automatically rejected during the parsing phase.

Scaling to Full-Page Applications
Transitioning from individual components to entire pages requires specific architectural evolutions.

Component Graph Generation
Instead of a single pass, the system would use a planning model to decompose a page into a tree structure. This identifies individual elements like navigation bars, hero sections, and footers, generating them in a logical dependency order.

Shared Design Token Context
To maintain visual harmony across a page, a global context object tracks used selectors and state interfaces. This shared data is fed into each generation step to prevent inconsistencies in padding, color usage, or interactive behavior.

Layout Orchestration Layer
A dedicated layout generator would create the top-level Angular container. This layer manages the high-level CSS Grid or Flexbox structures that position individual components according to the design system's spacing rules.

Incremental Validation
Validation would expand to include cross-component checks. This involves analyzing the assembled page for duplicate selectors or broken data bindings between parents and children, utilizing both code analysis and LLM-based architectural reviews.
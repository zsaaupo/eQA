# Project Understanding Development Plan

The first release starts with a ZIP uploaded to eQA and ends with an owner-scoped report for that project version. It shows what was submitted, which components and targets the analyzer found, where each fact came from, and which limitations affect testability. Source code is the only required input. Discovery and reporting are deterministic and have no AI runtime dependency. The next release adds one native capability for inclusive integer minimum validation in Django REST Framework (DRF).

## Starting point

- eQA already stores the original ZIP and publishes a private, hashed file manifest and extracted snapshot. `ProjectVersion` carries the snapshot UUID and original SHA-256. `ProjectIngestionJob` tracks extraction and recovery. Start understanding from a published `READY` version and verify the manifest and referenced bytes before accepting facts. [Models](../project/models.py) · [Intake](../project/intake.py) · [Snapshot publication](SNAPSHOT_PUBLICATION.md)
- The current manifest records paths, sizes, extensions and file hashes. Add classification, scope and exclusion reasons in a versioned analysis artifact. The existing ingestion thread pool handles archive work. Discovery gets separate job records and bounded processing, and native target preparation and execution require an isolated worker. [Ingestion worker](../project/worker.py) · [Thread-based ingestion](thread_based_ingestion.md)
- Extend the existing `/projects/` workspace and owner-scoped `/project/api/` routes. The version list already displays project versions and extraction status. Add understanding at the selected version so a later upload cannot change what an earlier report describes. [Project API routes](../project/urls.py) · [Workspace JavaScript](../static/js/projects.js)
- The V0.2 verification archive referenced by QA-WF-005 is a separate prototype. Its discovery and contract code are candidates for selective reuse after review. Its fixture checks and blocked native cases are historical evidence about that prototype. This eQA checkout pins Django 6.1.4 and DRF 3.18.3 for the control plane. QA-WF-005 proposes Python 3.12, Django 5.2 and DRF 3.16 as the starting **target worker** matrix, with exact patch versions and adapter build to be verified. [Control-plane dependency pins](../requirements.txt)

## Contract boundaries

| Contract | Development responsibility |
| --- | --- |
| UCIR 1.0.0 | Publish immutable, validated facts about components, targets, constraints, source references, relationships and limitations. Each document pins one adapter manifest. Preserve adapter and component identity when aggregating. |
| UQRS 1.0.0 | Match approved, pinned rules to typed facts. Generate bounded inputs and expectations backed by declared technical contracts or independently approved requirements. Preserve unresolved authority and conflicting expectations. |
| UTIR 1.0.0 | Compile immutable case revisions with typed steps, exact references, prerequisites and fixed assertions. Keep case revisions, execution manifests and attempt results traceable. |
| UTAS 1.0.0 | Define supported detection, discovery, preparation, execution and cleanup. Verify the manifest and actual build independently before dispatching native work. |

Use the supplied closed schemas and capability registry. Keep file assessments, component evidence, readiness, bindings, coverage and reports in eQA records. A source declaration can authorize a technical conformance check. Business policy needs independent evidence, and inferred or observed values retain their original authority.

## Milestone 1 — Static project understanding

```mermaid
flowchart LR
    A[Published project version] --> B[Verify and classify files]
    B --> C[Detect components and parse source]
    C --> D[Validate and publish UCIR]
    D --> E[Assess target testability]
    C --> E
    E --> F[Publish version-scoped report]
```

| Order | Work package | Implementation and exit check |
| --- | --- | --- |
| 1 | Snapshot handoff and jobs | Define the analysis record shapes and reason codes first. Enqueue after successful publication, with idempotent reconciliation for recovered and existing `READY` versions. Key the analysis request by version, snapshot or manifest identity, scope policy and analyzer release. Pin both the original digest and exact input manifest. Store status, attempts and progress durably and fence stale writes. Verify that duplicate triggers produce one analysis, recovery covers a crash between publication and scheduling, and a corrupt or missing snapshot produces a recorded failure. |
| 2 | File scope and component detection | Classify first-party source, tests, manifests, configuration, generated files and vendored dependencies. Record evidence and reasons for exclusions and skipped files. Detect component roots using manifests, settings, imports and entry points. Keep declared version ranges, resolved versions and unknowns distinct. Support one Django/DRF component for detailed extraction initially. Identify other evidenced components separately and record their support level. Verify that two recognizable Django apps retain separate identities even when only one falls within detailed extraction scope. |
| 3 | Static discovery and evidence | Build a bounded UTF-8 Python AST pass without importing submitted modules. Extract supported functions, classes, models, serializer fields and route candidates, with normalized paths, file hashes and inclusive line spans. Resolve supported import aliases and qualified names. Recognize literal DRF `IntegerField(min_value=...)` declarations as inclusive request-validation constraints when symbol and layer evidence support them. Preserve zero and negative integers. Record syntax errors, unresolved inheritance, computed values, dynamic routes and shadowed or ambiguous symbols. Verify that an unrelated malformed file leaves independent discoveries available. |
| 4 | UCIR publication and assessments | Validate JSON shape and semantic integrity before publication. Check unique IDs, component scope, edge endpoints, file hashes, line spans, value types, layer and authority. Use registered relationships such as `contains`, `validates` and `exposes` when evidenced. Keep unresolved relationships in limitations. Publish an immutable inventory revision and assign a disposition to every known in-scope target. A snapshot with no evidenced component still receives an understanding report with a limitation. Verify canonical output for identical inputs and rejection of false source references. |
| 5 | Readiness and user view | Record what each target could test and why it is eligible, blocked, unsupported or unresolved. Expose an owner-scoped asynchronous job/status API and paginated reads for the summary, components, targets and limitations under the existing version routes. Extend the Django template and JavaScript with **View understanding**, job progress, partial results and accessible empty and error states. Verify that a code-only ZIP produces a useful report even when no runtime can be prepared, and that cross-owner reads are denied. |

### Persistence and reporting

Use a dedicated Django `understanding` app linked to `ProjectVersion` and a framework-independent analysis module for parsing and validation. This is a proposed implementation boundary. Define these records before writing migrations.

| Record | Contents and lifecycle |
| --- | --- |
| Analysis job and attempts | Version, input and policy digests, analyzer release, status, lease generation, progress, attempt history and safe failure reason. Cover queued, running, complete, partial and failed outcomes. Coordinate deletion and publication so a late worker cannot recreate a deleted project's artifacts. |
| File assessment and component profile | Manifest file references, classification and exclusion reason, component root, language/framework evidence, entry points, declared versions and resolved versions when available. Allow revision when the evidence changes. |
| Inventory revision and evidence | Canonical UCIR, inventory digest, adapter identity and private evidence references. Bind every published source span to the manifest and its file bytes. Keep parser and binding diagnostics redacted in routine views. |
| Readiness and coverage ledger | Scope readiness by snapshot, component, adapter build, capability, environment and fixture/context as applicable. Record the affected targets and reason per prerequisite. Keep the source relationship graph distinct from the job prerequisite graph and detect dependency cycles in the latter. Track assessed, eligible, planned, attempted, evaluated, verified, blocked, unsupported and excluded as independent dimensions. Show untested targets and their dispositions. |
| Understanding report | Versioned view of snapshot scope, components, targets, declaration evidence, diagnostics, testability and unresolved areas. Show separate counts for discovered targets, assessed targets and behavioral outcomes, with explicit denominators. Display unknown discovery coverage as unknown. |

**Milestone 1 release gate.** From the existing upload flow, a user can open an understanding report and trace a supported serializer field to its source path, line span and file hash. A benchmark ZIP with an unrelated syntax error, a dynamic declaration and unavailable runtime prerequisites yields useful static results and scoped explanations. Every known in-scope target is accounted for, and no behavioral verdict is assigned by discovery. This covers the static portions of WF-01–05 and WF-17.

## Milestone 2 — First native validation profile

| Order | Work package | Implementation and exit check |
| --- | --- | --- |
| 6 | Worker design, preparation and binding | Specify authenticated job envelopes, leases, cancellation, artifact access, limits and result fencing before implementing native dispatch. Verify an exact runtime and adapter build in UTAS-compatible isolation with job-scoped source, approved dependency resources, synthetic settings and fixtures. Bind the actual submitted serializer class and field and record source, environment, configuration, fixture and build identity. Reconcile only source-backed runtime evidence into later immutable UCIR revisions. A missing service blocks only operations that require it. Gate dispatch on independent adapter conformance and the correct target binding. **WF-04, WF-07, WF-12, WF-18.** |
| 7 | Rule matching and case compilation | Use the bundled approved minimum rule and require `constraint.minimum@1`, `validation.invoke@1` and `validation.inspect_errors@1`. Match inclusive integer `request_validation` constraints with authorized expectations. Generate `m-1`, `m`, `m+1`, recording signed 64-bit overflow or budget exclusions. For `m=1`, expect `minimum_violation` at `0` and `no_minimum_violation` at `1` and `2`. Freeze UTIR and its execution manifest before dispatch, pinning inventory, source, rule, case, adapter/build, dependencies, runtime, fixture, configuration, review policy and limits. Retain draft candidates and reasons for work that cannot be dispatched. **WF-06, WF-12.** |
| 8 | Native observation and durable attempts | Exercise the supported submitted serializer path with otherwise-valid synthetic input and reliable field/constraint attribution. Fixture readiness establishes context and unrelated input validity without requiring the selected boundary to pass. The worker records observations and eQA evaluates the fixed assertions. Record missing context as blocked and uncertain attribution as inconclusive. Preserve every required assertion, including unevaluated entries, and every attempt. Fence late results and retry only eligible transient failures. **WF-08–WF-15.** |
| 9 | Cleanup and final report | Persist cleanup outcomes or quarantine references on every terminal path. Render plans, native observations, failures and blocked work alongside the static understanding. Preserve recorded mismatches when evidence or cleanup later fails, and surface evidence completeness separately. Reconstruct reports from durable records after recovery and make exports independently retryable. **WF-13–WF-17.** |

**Native release gate.** Run independent benchmarks on the certified version matrix. A correct serializer produces all three expected observations. A serializer that ignores its declared minimum fails below the boundary. An off-by-one defect fails at the boundary. Competing errors, unsupported versions and wrong bindings yield the specified non-pass outcomes. Worker failure, timeout and cancellation preserve earlier results and allow independent work to continue, and cleanup is recorded. Scope the report's behavioral claims to the selected serializer minimum. Full HTTP, database, browser, arbitrary-function and additional-framework execution each require a later verified profile.

## Verification plan

- **Contract checks.** Bring in the supplied schemas, capability registry and relevant fixtures with provenance. Run the bundled conformance checker and add negative eQA checks for invalid references, wrong layers, unknown capabilities and mismatched digests. The supplied checker covers structural and selected semantic fixtures. Native certification has its own gate.
- **Static benchmarks.** Cover equivalent alias and formatting forms, zero and negative bounds, boolean versus integer, database versus request layer, unresolved dynamic declarations, multiple components, malformed files, version ambiguity, and digest and span validation. Repeat analysis against the same inputs to verify stable identities and canonical facts.
- **Django integration.** Verify upload through report, original and extracted source hash preservation, existing-version and recovered-version analysis, duplicate enqueue, stale result fencing, storage failure, ownership, deletion coordination and partial report rendering. Run Django checks, migration consistency and the existing intake regression suite alongside the new workflow checks.
- **Native integration.** Cover the three release benchmark serializers, competing errors, wrong bindings, unverified builds, deadlines, cancellation, duplicate results, partial evidence, cleanup and quarantine. Include a release check that report denominators distinguish discovery, plans, attempts, evaluated assertions and verified behavior.

### First implementation ticket

Define the analysis job, analyzed-file and inventory revision contracts. Connect one verified `READY` snapshot to an idempotent discovery job. Deliver a read-only version summary that shows the snapshot digest, classified files, one evidenced DRF component and one source-backed serializer field. Use that path to verify publication, ownership and artifact references before expanding the extractor.

### Specification basis

QA-WF-005 §§3–5 and §§7–13 guide artifacts, continuation and release gates. UCIR §§2–10 define discovery and provenance. UQRS §§3–7 define matching and authority. UTIR §§3–7 and §9 define cases, manifests and attempts. UTAS §§4–10 define adapter operations, isolation and conformance. The associated Foundation v1 `capabilities.md`, `schemas/`, `examples/` and `conformance/` provide the executable contract fixtures.

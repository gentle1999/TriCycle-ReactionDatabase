# Data Model and Storage Boundaries

[中文](../data-model.md) | [Documentation index](README.md)

> Current implementation contract. Dated design and acceptance records are
> historical evidence, not a substitute for this document.

## Domain Axes

```text
Raw facts
RustFS object -> ArtifactFile -> ParseRevision -> CalculationSegment -> CalculationFrame
                                      |                                  |
                                      `-> ArtifactIngestion               `-> Geometry

Chemical identity
MolecularFormula -> MolecularTopology -> Geometry
                         |                 `-> MolecularTopologyDerivation
                         `-> MolecularTopologyAbstraction
                              specific_topology -> general_topology

Reaction path
TransitionStateInference -> LogicalReaction -> MappedReaction -> Node -> NodeGeometry -> Geometry

Logical/concrete membership
LogicalReactionParticipant -> LogicalParticipantConcreteTopology -> concrete MolecularTopology
MappedReactionParticipant -> concrete MolecularTopology
```

`ArtifactFile`, `ParseRevision`, and `CalculationFrame` provide file and parser
provenance, not chemical or reaction identity. `MolecularFormula ->
MolecularTopology -> Geometry` holds reusable chemical facts. The axes meet at
a frame's Geometry binding. Organizations, projects, memberships, and external
identities form a separate authorization axis.

ArtifactFile.notes is project-managed metadata for experiment-batch context,
source explanations, or follow-up processing information that is not present in
the source file itself. It is not part of the RustFS content hash and is not
overwritten by reparsing. MolOP 0.2.18's unified `comments` container is stored
as parsed provenance: the file-level container is `ParseRevision.comments`, and
the frame-level container is `CalculationFrame.comments`. Both preserve ordered
`items` with text, semantic kind, source format, raw spelling, and format-specific
metadata. They are read-only parse results and are not conflated with the
user-editable `ArtifactFile.notes`; reparsing replaces them with the new revision's
containers.

## Formula, Topology, and Geometry

`MolecularFormula` records elements and isotopes only. Its authoritative range
query representation is `element_count_vector`, ordered by atomic number;
frequent exact compositions are additionally projected into GIN-indexed
`element_count_tokens`. Charge, radical electrons, bonds, and stereochemistry
belong to a topology.

`MolecularTopology` stores the MolGR-reconstructed graph, formal charge,
radical-electron count, fragment count, stereochemical state, and graph hash.
For a trusted MolGR graph, the database clears transient properties and builds
RDKit ring information only. It does **not** call `SanitizeMol`, add hydrogen,
infer radicals, or canonically reorder atoms. MolGR atom order and electronic
annotations therefore remain aligned with quantum-chemical coordinates.
`suspicious_fallback` graphs are persisted with provenance, but cannot be used
as TS endpoint reactants or products.

`canonical_isomeric_smiles` remains the public field name for compatibility;
its value is an explicit-hydrogen isomeric SMILES projection of the MolGR graph,
not a scaffold or implicit-hydrogen representation. A graph that cannot produce
SMILES is still stored and inspectable through its binary Mol and `graph_hash`.
The versioned graph serialization includes elements, isotopes, bonds, formal
charges, radical electrons, stereochemistry, and explicit hydrogens. A
`MolecularTopologyDerivation` records MolOP/MolGR versions, configuration, and
reconstruction evidence independently from graph identity.

`Geometry` is an E(3)-invariant coordinate equivalence class under one
topology. It stores one display RDKit 3D Mol, lossless internal coordinates, and
database query projections. Its identity includes topology, versioned internal
coordinates, **total charge**, and **spin multiplicity**: equal coordinates with
a different electronic state are distinct Geometry rows. A CalculationFrame
retains source Cartesian coordinates, print precision, source-to-geometry
permutation, and rigid transform. Vibration, gradient, and Hessian arrays are
always interpreted in source atom order. XYZ downloads write total charge and
multiplicity in the comment line.

Topology cards count each visible Geometry once in `geometry_count`. Those
with thermodynamic data contribute to `thermodynamic_geometry_count`.
The `conformer_count` subset also requires at least one nonempty spectrum.
All visible nonempty spectra must agree on the imaginary frequency count.
A geometry bound to a TS node requires exactly one imaginary frequency.
All other geometries, including those bound only to endpoints, require zero.

Geometry matching requires the same project, topology, canonicalization version,
total charge and spin multiplicity. Policy v5 uses printing precision to filter
internal coordinates. If either plane has an angle within 30° of 0° or 180°,
the periodic torsion difference is weighted by the smaller sine of the two
angles. Undefined torsions at collinearity are ignored. Distances and bond
angles must still match.

For different hashes, a proper rotation and translation align atoms in topology
order. The component RMS error must be within the coordinate tolerance and the
maximum absolute error within 2.2 times that tolerance. Verified geometries with
nonempty frequency data take priority even over an exact hash without such
evidence. Ties favor an exact hash, then smaller RMS and maximum errors, then
geometry ID. This preserves source coordinates, topology, stereochemistry and
atom mapping.

### Stereo topology abstraction and concrete membership

The model has two topology semantics, both represented by independent
`MolecularTopology` rows:

- **Strict concrete topology:** reconstructed by MolGR from an actual
  calculation endpoint. It retains the atoms, bonds, explicit hydrogens,
  electronic annotations, and stereochemistry proven by that 3D endpoint. It
  is the fact source for Geometry and strict `MappedReaction` rows.
- **Logical/general topology:** materialized only when an abstraction is
  requested. It is copied from a strict topology while selectively clearing
  specified stereo features. It is a LogicalReaction query topology; it has no
  calculation coordinates and never overwrites a concrete topology.

`MolecularTopologyAbstraction` stores a directed edge:

```text
specific concrete topology -> general abstract topology
```

An edge requires the same elemental/isotopic composition, atom count, formal
charge, and connectivity. Every stereo constraint retained by the general
query must be satisfied by the concrete target, and the concrete target must
have at least one assigned atom- or bond-stereo feature omitted by the general
topology. Writes use stereo-aware graph matching and reject self-edges and
cycles. Each edge stores the abstraction policy, match schema, atom
correspondence, and abstracted features for audit and versioned recomputation.

`molecular_topology.is_stereo_abstraction_upstream` is an explicit capability
marker for a valid abstraction upstream. It is not inferred from `unknown`,
`unassigned`, `ambiguous`, or ordinary parse failure states. Only a reviewed
abstraction projection may set it. If no marked matching upstream exists, the
effective upstream is the topology itself; no self-edge is persisted.

The relation is a lazily materialized DAG, not a stereoisomer generator:

- strict topology creation searches existing marked upstreams with the same
  composition and registers matching edges;
- abstraction creation checks already materialized concrete downstreams and
  backfills the reverse side of the relation;
- concrete-member queries traverse existing edges from
  `general_topology -> specific_topology`;
- the system never expands the power set of all theoretical stereo features or
  creates an unrequested hypothetical configuration.

Source-order imports defer relation discovery to the flushed reconciliation
barrier. Expansion validates links from existing strict topologies to abstract
roots before reading the current concrete memberships; an empty cache from an
earlier precursor-only import cannot hide a newly created reaction. Equivalent
legacy traversals proven by a stereo-aware atom bijection contribute one
expansion candidate, preferring a Geometry-backed row. Source topologies,
coordinates and atom-map arrays are retained.

Ordinary, source-order and legacy bulk imports use the same abstract logical
identity. Import flags affect mapping authority and reconciliation timing;
they cannot create a second logical reaction keyed by a strict configuration.

For example, two independent stereo centres may form a diamond: a two-centre
concrete topology connects to one-centre-A and one-centre-B topologies, which
both connect to a common no-centre-specific topology. A concrete topology can
have multiple abstraction paths, and one general topology can converge multiple
concrete descendants.

An abstraction clears only explicitly selected features. Clearing E/Z also
clears the adjacent single-bond direction flags used to serialize that E/Z;
unrelated E/Z, R/S, and other stereo information must remain. A global
`useChirality=False` match or a rule that clears all stereo merely because an
atom is nitrogen is not an acceptable substitute for selective projection.

Chemistry policies are code-owned and versioned in
`src/tricycle_reaction_db/core/chemistry_config.py`:

| Policy | Current value | Meaning |
| --- | --- | --- |
| `CALCULATION_PROTOCOL_VERSION` | `calculation-protocol-v3` | calculation-protocol identity; case-insensitive canonical functional, basis, and dispersion fields |
| `FORMULA_COMPOSITION_VERSION` | `formula-composition-v1` | formula/isotopic-composition identity |
| `TOPOLOGY_IDENTITY_VERSION` | `topology-identity-v1` | strict molecular-graph identity |
| `TOPOLOGY_SOURCE_ORDER_STEREO_IDENTITY_VERSION` | `topology-source-order-stereo-identity-v1` | source-order and stereo identity |
| `TOPOLOGY_DERIVATION_VERSION` | `topology-derivation-v1` | topology reconstruction evidence |
| `GEOMETRY_CANONICALIZATION_VERSION` | `geometry-internal-coordinates-v1` | Geometry internal-coordinate identity |
| `STEREO_ABSTRACTION_POLICY_VERSION` | `topology-stereo-abstraction-v1` | DAG edge and projection policy |
| `STEREO_ABSTRACTION_MATCH_SCHEMA_VERSION` | `topology-stereo-abstraction-match-v1` | abstraction evidence format |
| `INVERSION_STEREO_PROJECTION_POLICY_VERSION` | `reaction-inversion-stereo-projection-v5` | reaction-level dual-sided inversion projection |
| `LOGICAL_PARTICIPANT_CONCRETE_MATCH_POLICY_VERSION` | `logical-participant-concrete-match-v1` | logical-to-concrete participant matching |
| `GEOMETRY_MATCH_POLICY_VERSION` | `geometry-internal-coordinate-match-v5` | Geometry matching policy |
| `REACTION_GEOMETRY_LINK_METHOD` | `topology-identity` | reaction/Geometry linking method |
| `REACTION_GEOMETRY_LINK_POLICY_VERSION` | `reaction-geometry-link-v1` | reaction/Geometry linking policy |
| `GEOMETRY_ENERGY_POLICY_VERSION` | `geometry-energy-view-v1` | Geometry energy read model |
| `MAPPED_REACTION_THERMODYNAMICS_POLICY_VERSION` | `mapped-reaction-thermodynamics-v1` | mapped-reaction thermodynamic projection |

The currently registered inversion-labile rules use three atom SMARTS patterns:
`[#8,#16,#34;X3;v3;+1]`, `[#7,#15,#33;X3;v3;+0]`, and
`[#9,#17,#35,#53;X3;v3;+2]`. They are atom rules, not bond rules. After
matching an atom, the service examines adjacent bonds and stereo reference atoms
to find dependent C=N E/Z or other neighboring stereo features. Adding or
changing a reversible centre requires a reviewed rule and version; an
environment variable must not silently change persisted chemical identity.

## Project Identity and Import Manifests

A project's `slug` is its stable canonical slug within an organization and `name` is its display
name. New projects also persist the authenticated user as `owner_user_id` and
`created_by_user_id`. `data_source`, `model_checkpoint`, and `calculation_protocol` retain the
confirmed source, model/checkpoint, and calculation-protocol JSON at creation time. Legacy projects
may keep these identity fields nullable until migration or an explicit management operation repairs
them; an importer must never infer them from filenames.

Archive imports first produce an `ArtifactManifest`. Each entry records `archive_sha256`, the
archive-relative path, a controlled staging path, file SHA-256, size, media type, Gaussian
classification, and selection status. Registration and start re-check regular-file status, path
containment, link count, and SHA-256; only `selected` entries enter ingestion, while filtered/rejected
entries remain recorded. The staging path is deployment placement rather than manifest identity, so
relocating the staging root does not create a duplicate job.

The database's `UploadBatch` is the canonical `ImportJob`, and `UploadBatchItem` is its
`ImportJobItem`. Project, archive, relative path, and file SHA-256 form the stable item identity.
MCP registers, starts, pauses, resumes, cancels, retries, and queries jobs; it does not receive tar
bytes or arbitrary server paths. File bytes are read only by the controlled staging worker, and job
state, item state, error codes, artifact/revision references, and audit events are durable.

## Ingestion and Parse States

Browser uploads, batch uploads, explicit reparse, and the local
`tricycle-import-artifacts` CLI use the same application upload service. The
CLI differs only by using local paths as its byte source. Every ingress path
first creates the durable batch/item and stages a verified object in RustFS;
calculation ingestion remains `pending` while the item is `staged`. An
independent `tricycle-upload-worker` continuously claims small pages with a
bounded prefetch controlled by `TRICYCLE_UPLOAD_WORKER_PREFETCH_FILES`, reads/
verifies the existing objects, and calls the shared MolOP process pool and
persistence path. It does not upload objects again or add a parser per
request/session. MolOP is not owned by the HTTP request or browser lifecycle,
so a page reload, route change, API restart, or worker restart cannot discard a
staged file. Object identity and content hashes are never overwritten in
place. A successful reparse first deletes every old `ParseRevision`, its
segments, frames, inferences, and related revision-owned bindings, then builds
the new materialization from the RustFS source. A failed reparse keeps the raw
object but marks ingestion `failed`; it does not restore deleted parse state.

The only upload-batch item state flow is:

```text
queued -> uploading -> staged -> processing -> succeeded
                                      \-> failed
```

`queued` means only that the manifest exists; the browser has not yet handed
the file bytes to the server. Such a file must be selected again after a page
reload because the server cannot obtain a local file that it never received.
The server persists `UploadBatchItem.content_sha256` when the item enters
`uploading`. If a process dies after RustFS accepts the bytes but before the
queue item is linked, `recover_stale` finds an available object by project,
size, artifact kind, and hash and restores the item to `staged`. Worker claims
use row locks, `SKIP LOCKED`, and expiring leases; a stale result cannot
overwrite a newer lease holder.

`uploading_count`, `staged_count`, `processing_count`, and the three terminal
counts form the batch progress model. The frontend incrementally synchronizes
items using the batch `updated_at` watermark so an item that crosses multiple
states between polls cannot remain displayed in an obsolete state.

One parse creates one `ParseRevision` and persists every recoverable segment
and frame. A frame-level normalization or persistence error does not discard
other successful frames in the same file. A file with no recoverable calculation
frame remains an artifact, but is `filtered`, not `succeeded`. An
`ArtifactIngestion` remains `pending` while RustFS data waits for a worker; the
worker changes it to `processing` when it claims the staged object and starts
MolOP/frame work. Heartbeats renew the processing lease and an expired lease
returns the ingestion to `pending` for recovery. Visible states are
`pending`, `processing`, `succeeded`, `partial`, `filtered`,
and `failed`. Explicit reparse deletes all old revision-owned rows before
creating the new revision, so one artifact cannot expose two parse
interpretations at once. A parsing or persistence failure leaves no old parse
materialization to fall back to.

`ParseRevision.running_time_seconds` stores the file-level calculation runtime
reported by MolOP. `CalculationFrame.running_time_seconds` stores per-frame
runtime; the file-level value has different semantics and must not be replaced
by a sum of frame runtimes.

Local import is a streaming RustFS staging queue. `IMPORT_PIPELINE_WINDOW_FILES`
sets the prefetched staging window; the CLI does not run MolOP. The worker's
`TRICYCLE_UPLOAD_WORKER_PREFETCH_FILES` bounds continuous staged-item prefetch,
and `TRICYCLE_MOLOP_BATCH_N_JOBS` sets the shared parser-pool process count;
`-1` uses all CPU cores visible to the worker. Meanwhile
`IMPORT_COMMIT_BATCH_FILES` is retained only for CLI compatibility. Bound
`OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, and `MKL_NUM_THREADS` inside the
shared parser workers. Calculation-output imports reject unambiguous
JSON/CSV/structure sidecars before staging. Identity preparation and staging
use bounded transactions, and transient database/resource failures remain
retryable in the state file.

See [recommended import settings](development.md#recommended-import-settings) for
low-resource and throughput-oriented starting profiles.

## TS Endpoint Inference and Reactions

### TS endpoints are the 3D fact source

Every frame is persisted normally. TS and `suspicious_fallback` Frames request
MolOP evidence from positive and negative imaginary-mode displacements. A
fallback Frame itself is still examined; an inference is rejected only when an
endpoint is `suspicious_fallback`. The reference coordinates, vibration mode,
and both displacements use one source atom order, so endpoint inference does
not recover correspondence through graph isomorphism or perform canonical atom
reordering.

Endpoint total charge and multiplicity inherit from the TS. For multiple
fragments, formal charge and radical electrons are summed from the actual atom
annotations. Strict reaction facts are formed in this order:

```text
TS frame + imaginary mode
  -> positive/negative displaced 3D endpoints
  -> MolGR endpoint graph with source atom order
  -> strict concrete MolecularTopology and Geometry
  -> exact atom maps from source correspondence
  -> strict MappedReaction and mapped_reaction_smiles
```

One local valence projection is applied before endpoint topology creation.
For a verified Diels–Alder center, a single reacting
`[S+]=[C-]-[C-]=[S+]` fragment can be represented as `S-C#C-S` when the
same four source atoms give `S-C=C-S` in the adduct. Both carbon atoms must
participate in the two new bonds, with no other connection change. The
projection preserves atom order, coordinates and net charge. The signed
endpoint provenance retains the original mapped reaction and source indices
under `da_sulfur_alkyne`. The ordinary exact-topology rule then applies to
substrate thermochemistry.

`mapped_reaction_smiles` is an explicit-H, isomeric, atom-mapped serialization
of the strict endpoint 3D graphs. It is a query/persistence projection, not the
source of topology or Geometry. A normal 2D SMILES must not be used to project
stereochemistry back onto the 3D facts. Endpoint topology, charge,
multiplicity, displacement ratio, and source-coordinate hash remain auditable
inference evidence. Different reactant and product graphs are expected; their
explicit-H SMILES, radical-stripped SMILES, and graph hashes need not match.

Reactant/product order is a storage convention, not the direction of an
inversion rule. The sign of the imaginary mode does not itself define chemical
direction; direction policy and all rejection reasons remain inference evidence.

### Verified bidirectional IRC evidence

Files without a registered review continue to use imaginary-mode inference. A
trusted intake can register a reviewed pair through
`verified_irc.register_verified_irc`. The reviewer must first verify that both
trajectories originate at the same TS and terminate normally. Supply the parsed
source, the bytes of an auxiliary ZIP in the same project, each trajectory's
member name and digest, its first step and endpoint aligned in TS atom order,
and the reviewed stereospecific mapped reaction. Registration verifies the
archive and the two independent trajectory digests. An upload title, filename
or metadata cannot register evidence.

`ArtifactIngestion.verified_irc_evidence` stores reviews by source frame index
and survives revision cleanup, retries and parser metadata resets. Reparse and
offline rebuilds verify the project, file IDs, digests, attachment availability,
TS coordinates, atom order, charge, multiplicity and single imaginary mode.
Both first steps and endpoints must agree with their signed projections.
MolGR must reproduce the reviewed mapped stereochemistry on both sides. A
mismatch raises an error and preserves the review. The service never fills in
one side of a reviewed pair with a harmonic displacement.

Shared snapshots contain only the initial parse. The service restores reviewed
frames on a project-local copy during persistence. It records `verified_irc`
as `inference_settings.endpoint_selection`, with the attachment, trajectory
digests, point numbers and projections in endpoint provenance. Other frames
retain their own inference results.

### Strict reactions, logical reactions, and inversion-labile centres

`MappedReaction` is one strict concrete reaction: every participant has a
concrete topology, a complete atom mapping, and mapped reaction text serialized
from those strict topologies. `LogicalReaction` is the retrieval abstraction;
its participants use abstract topologies and it is not a Geometry or a concrete
configuration. One logical reaction may contain multiple configuration-specific
mapped reactions.

Logical projection runs only for a complete strict mapping and treats both
sides symmetrically:

```text
strict mapped endpoints
  -> inspect inversion-labile atoms on both sides
  -> collect authoritative atom-map numbers
  -> propagate the same map set to both endpoints
  -> clear only stereo features dependent on those maps
  -> persist/reuse logical topologies and abstraction DAG edges
  -> create/reuse LogicalReaction
```

The three patterns exclude bridgeheads and sulfinyl sulfur in both `S=O` and
`[S+][O-]` representations. Each protected center retains its
configuration even if the same atom is labile on the opposite side. Both ordinary frames (including trusted MolGR graphs) and
displaced TS endpoints use their own coordinates to determine handedness for pyramidal trivalent bridgehead nitrogen
with three distinguishable paths. For labile atoms the service examines adjacent bonds,
neighboring atoms, and double-bond stereo reference atoms. Thus a matching
trivalent atom in a product or TS can supply the labile atom map even when the
corresponding reactant atom has another valence state, allowing dependent
neighboring E/Z to be cleared. The rules are dual-sided and must not be applied
only to a presumed reactant or product.

Projection clears only the selected atom chirality, dependent double-bond E/Z,
and the adjacent single-bond directions used to serialize that E/Z. Unrelated
E/Z, R/S, connectivity, explicit hydrogens, formal charge, and radical
annotations remain. Without a complete mapping, the rule cannot be propagated
across endpoints and the service must not fabricate a strict `MappedReaction`.

### Bidirectional logical/concrete membership

`LogicalReactionParticipant.topology_id` stores the abstract query topology;
`MappedReactionParticipant.concrete_topology_id` stores the strict concrete
topology. They are connected independently through
`LogicalParticipantConcreteTopology`:

```text
LogicalReaction
  -> LogicalReactionParticipant (abstract topology)
      -> LogicalParticipantConcreteTopology
          -> concrete MolecularTopology

MappedReaction
  -> MappedReactionParticipant
      -> concrete MolecularTopology
```

Candidates are first narrowed by formula, atom count, and formal charge. The
abstract topology is then the query and the concrete topology is the target for
stereo-aware molecular-graph matching. Topology-hash equality is not the final
membership condition; a hash is only a candidate index. Matching must preserve
connectivity and every stereo constraint retained by the abstract query. It
must not equate different fragments, electronic states, or compositions.

Membership can exist without a complete reaction mapping. It records the match
policy, schema, candidate count, atom correspondence, and recomputable audit
metadata, but does not fabricate a `MappedReaction`. If multiple legal graph
matches exist, all candidates are retained and reaction-level mapping, side,
and occurrence constraints must resolve them; the first match is never chosen
arbitrarily.

Both creation orders are supported:

1. **Concrete topology before logical reaction:** when a logical participant is
   created, traverse already materialized DAG descendants and register every
   matching concrete member; do not generate hypothetical configurations.
2. **Logical reaction before concrete topology:** when a new topology is
   created, search existing logical participants with the same graph-match
   policy and register membership. If the LogicalReaction has a complete mapped
   reaction template, create a new strict mapped reaction; otherwise keep only
   the concrete membership.

### Mapping transfer for a new concrete configuration

All mapping normalization and transfer compose atom-order permutations through
canonical representations. Subgraph matching is prohibited, including fallback
paths. Canonical witnesses must pass complete graph and stereo validation; an
unverifiable correspondence is rejected. Symmetry witnesses are not claimed to
enumerate every possible assignment.

A new concrete topology does not need to carry a new atom-map text. If it is a
member of a logical participant and a complete strict mapping template exists
under that LogicalReaction, mapping is transferred through two graph
correspondences:

```text
source concrete atom
  -> abstract topology temporary atom index
  -> target concrete atom
```

The existing mapped reaction is the only source of atom-map labels. Both source
and target concrete topologies must match the same abstract topology; composing
those correspondences yields complete target atom maps. The target SMILES is
serialized from the target 3D topology only after mapping is complete and is
never used as the mapping source.

Policy `canonical-reactant-joint-correspondence-v3` resolves ties around
stereocentres using both endpoints. It applies each candidate permutation to
both original graphs and selects the lexicographically smallest fully labelled
reaction, preserving bridgehead nitrogen and sulfinyl sulfur configurations.
The search rejects inputs requiring more than 4096 states. A repeated import
can reuse historical numbering after checking all concrete participant slots
and the complete correspondence. The source witness then uses the saved labels.

Symmetric atoms use the representative selected by canonical traversal. The
composed correspondence must preserve both complete reaction graphs; if it cannot
be validated, transfer fails without searching alternative subgraph embeddings.
After a successful transfer, `mapping_hash` is computed from the target strict
mapped SMILES. Within one LogicalReaction, `(logical_reaction_id,
mapping_hash)` is the strict text identity; the same canonical mapped text must
not create a second mapped-reaction row.

Automatic expansion first reuses a mapping with the same concrete stereo topology
in each participant slot and the same complete connectivity atom correspondence.
It does not manufacture alternative atom-to-stereocentre assignments for an
already represented configuration. Direct TS ingestion retains strict mapped
identity: independently observed assignments remain separate. Cleanup may retire
a redundant derived assignment only if no TS inference references it, preserving
verified geometry evidence on the retained mapping.

A template-derived mapped reaction may reuse the source mapped reaction's TS,
endpoint evidence, and Geometry links only within the same project, while
retaining its own mapped-reaction, participant, and node rows. A different
project must materialize its own derived rows from an authorized `ArtifactFile`;
TS/endpoint/Geometry/reaction rows never cross that project boundary, and the
process does not invent or duplicate new calculation facts.

Each TS Geometry must independently reconstruct the target mapping from both
displaced endpoints of its own calculation frame. First verify the exact source
reaction on both sides. Use one atom correspondence to compare both sides of
the target. Only stereo differences covered by the non-bridgehead inversion
rules may be ignored when sharing TS evidence. Bridgehead nitrogen, other stable
stereocenters and isotopes must agree. Concrete reactions and their endpoint
geometries retain their full stereochemistry. A match
on one side, missing endpoints or a verified sibling binding alone cannot
establish the association. Unchanged participants may still reuse endpoint
geometries. This applies to single-file imports, batch imports and backfills.

Use `scripts/audit_mapped_reaction_atom_mappings.py` to check historical rows
without writing data. Recovering lost bridgehead nitrogen stereo requires
reprocessing the source calculations and rebuilding the affected reactions.
Updating SMILES or a policy version alone cannot restore that evidence.

### Bidirectional Geometry/reaction binding

Geometry must bind a concrete topology:

```text
Geometry.topology_id == MappedReactionParticipant.concrete_topology_id
```

`MappedReactionNode` describes a path state, `MappedReactionNodeGeometry`
connects it to actual Geometry, and `MappedReactionNodeGeometryMapping` records
the Geometry atom order to mapped-atom correspondence and its verification
evidence. Mapped-reaction creation backtracks over existing concrete Geometry,
thermodynamic data, and no-imaginary-frequency frames; Geometry creation also
looks up existing mapped participants and fills the node/Geometry links. An
abstract logical topology has no 3D conformer and cannot serve as Geometry
evidence.

### Reaction identity and validation boundary

`LogicalReaction` deduplicates the two-sided abstract topology multiset,
side/participant order, and chemical electron annotations. It does not depend
on filenames, directories, coordinates, Geometry, or reaction names.
`MappedReaction` uses the canonical strict mapped-reaction text's
`mapping_hash` as text identity and requires conserved atom maps plus matching
participant count, role, and stoichiometry.

Persistence validation only confirms that the text agrees with the resolved
concrete topologies and atom maps, that RDKit can parse it, that canonical text
matches `mapping_hash`, and that both sides have the same map coverage. It must
not infer, correct, or rewrite E/Z, R/S, explicit hydrogens, or atom
correspondence already established by the 3D source. Inconsistency rejects
persistence and preserves error evidence instead of silently changing a label.

The system never auto-labels an inferred reaction as cycloaddition or another
class. Queries that need concrete configurations operate on `MappedReaction`
rows and may group the results by `LogicalReaction` for presentation.

## Queries, Visibility, and Derived Values

Except for immutable `ArtifactFile`, all frame, geometry, topology, reaction,
inference, formula, and thermodynamic reads require an explicit `project_id` and
the current authenticated user's permission on that project. Missing or
unauthorized scope fails closed (the API rejects the scope and service queries
return no object/rows). The user boundary comes from the authenticated principal,
never from a client-supplied user id. Equal content, graph, or reaction hashes
never make a derived row reusable across users or projects. The only exception is
raw `ArtifactFile`, which may reference one RustFS cache object from multiple
projects; its catalog row is still project-filtered and public reads do not expose
parse status or other derived metadata. Large Geometry lists use the project
geometry catalog and inexpensive predicates such as elemental composition before
structural, frequency, or thermochemical conditions. Pagination is deterministic,
supports explicit sort fields and direction, and the UI prefetches adjacent pages
while showing an in-progress state. Historical roots without one unambiguous owner
are recorded in the isolation quarantine and excluded from ordinary project
queries.

RDKit binary Mol, reaction, and fingerprints are query projections, not the
authoritative graph or geometry identity. `GeometryEnergyView` and reaction
thermodynamic profiles are versioned derived read models that select a source
Frame/Protocol and report `selected`, `missing`, or `ambiguous`; they never
rewrite original observations.

The mapped reaction Gibbs diagram draws one curve per profile with finite
reactant, TS and product Gibbs energies. Each curve uses its own reactants
as zero and identifies its level of theory, temperature and pressure. The
default view compares all complete profiles. Selecting a profile isolates
its curve. When none is complete, a labelled fallback can show node energies
from one complete reaction edge for older records.

Before profile refresh, a participant still referencing a no-frame legacy topology
may switch to a calculation-backed, strictly equivalent member of the same logical
slot. Canonical atom-order composition must preserve its labelled stereo graph.
Different stereoisomers are never substitutes. Existing calculation-backed
participants, raw geometries, frames, and signed TS endpoints remain unchanged.
Coordinate mappings are validated against Geometry atom order.

The independent profile worker continuously audits all mapped reactions in
ID-ordered pages, even when the refresh queue is empty. For unqueued reactions,
canonical-verified legacy references, unmaterialized generations, or outdated
policy versions enqueue durable refresh work. References, atom maps, and profiles
are updated together in the actual refresh transaction. Existing jobs retain
their lease and retry behavior. Null energies caused by incomplete sources alone
do not trigger repeated refreshes.

The four profile `*_running_time_seconds` fields store file CPU seconds for the
reactants, transition state, products and full path. Each row includes the union
of its electronic and thermochemistry protocols. Matching uses the same
normalized level identity as energy selection. Thermal assumptions add no
separate calculation. For example, a native Gaussian profile excludes ORCA
single points. A corrected profile includes both the Gaussian optimization and
frequency files and the ORCA single points.

Each stage includes files from all conformers bound to that mapped reaction
through `MappedReactionNodeGeometry`, including non-primary conformers and
those above the energy minimum. The node role determines the stage. A topology
match or an inference alone cannot add a file. For example, a TS optimization
frame matching a product topology does not add product time. A stage with no
matching files stays blank and contributes nothing to the total.
Each stage and the full path independently deduplicate files by `ArtifactFile`
and read `ParseRevision.cpu_time_seconds` from the latest represented revision.
Missing file CPU time leaves that stage and the path total unknown. Wall time
and per-frame sums never fill a gap. The CSV applies these rules on live data,
dividing seconds by 3600 for `reactants_cpu_time_hours`,
`transition_state_cpu_time_hours`, `products_cpu_time_hours` and
`total_cpu_time_hours`.

Exports also include `substrate_pair_key`, `substrate_pair_reaction_count`, and
the same four CPU-hour columns prefixed with `substrate_pair_`. The group is the
unordered multiset of canonical stereo reactant topologies and stoichiometric
coefficients, scoped to all accessible mappings in the current project. Atom
maps, reactant order, and legacy topology IDs do not affect grouping; stereo
does. Stage totals union source files across all group members before deduplication,
and the overall total unions files across stages. They are not sums of mapping
totals. Group totals depend on the required protocols of the row and stay
independent of export filters, energy conditions and pagination. Different levels
can share files, so summing rows can double-count CPU time. Incomplete reactant definitions leave group fields empty while preserving
individual costs. Export only reads data and does not modify signed TS endpoints
or other source records.
The `mapped_reaction_url` column provides an absolute link to the mapped reaction detail page,
including its `project_id` scope.

Thermodynamic statistics and CSV exports apply structure, concrete topology,
and endpoint compatibility filters to each `MappedReaction`. All conditions
in a boolean expression must hold for the current mapping; sibling mappings
cannot satisfy separate conditions on its behalf. Energy ranges and presence
filters apply to the current profile row. Logical reaction key/hash/class
fields remain parent metadata filters and do not include unmatched siblings.

## Storage and Deletion

Raw files live in RustFS/S3 and PostgreSQL records their locator, content hash,
authorization, and parse results. Buckets are private and all downloads pass
project authorization in the API. Upload compensation removes the current
pending object after failure; `tricycle-rustfs-gc` is an infrequent, auditable
crash-recovery measure. Artifact deletion creates a `retired` tombstone and
removes the managed object without erasing established audit facts.

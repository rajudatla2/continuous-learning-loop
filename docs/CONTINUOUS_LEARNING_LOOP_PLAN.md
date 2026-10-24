# Continuous Learning Loop design

The current implementation is described in [Software Factory integration](SOFTWARE_FACTORY.md),
[governance](GOVERNANCE_MODEL.md), and [GBrain setup](GBRAIN_SETUP.md).

The loop captures outcomes, proposes scoped lessons, freezes evidence, obtains
independent review, promotes current guidance and measures later outcomes.
It does not train model weights. Runtime and model selection belongs to the
adopting organization; the local default requires no hosted model.

CLL owns capture, reflection, lesson lineage, retrieval, evaluation and governed
publication. The companion platform owns factory projections, execution gates
and workload-authenticated GBrain access. Keep integrations as adapters and
reuse the CLL package rather than copying it into the platform.

Executable checks support acceptance evidence. Human outcome verification and
independent review establish what worked. Repetition raises confidence but does
not approve guidance. Shared memory is evidence, not authority.

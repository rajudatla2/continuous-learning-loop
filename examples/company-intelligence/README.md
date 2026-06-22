# Company Intelligence Examples

This directory contains neutral examples for a CLL + GBrain Company
Intelligence setup.

The `acme/` example was generated with:

```bash
PYTHONPATH=. python3 -m cll.cip_cli init \
  --tenant acme \
  --company-name "Acme Co" \
  --trust-tier strict \
  --functions eng,ops,support,product \
  --flagship sdlc \
  --cll-root examples/company-intelligence/acme \
  --gbrain-mode existing
```

Use it as a shape reference, not as a production config. For a real company:

1. Run `cip init` into a separate instance root.
2. Point `project_root` and `orchestration_root` at real local paths.
3. Replace example source ids with your GBrain source ids.
4. Provision publisher credentials outside the repo.
5. Keep `data/` and secret env files untracked.
6. Run `cll doctor`.

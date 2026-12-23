# Kaiacord documentation

| Section | Pages |
|:--|:--|
| **[Getting started](01-getting-started/)** | [Installation](01-getting-started/installation.md): full setup, optional hardware · [Quick start](01-getting-started/quick-start.md): first launch |
| **[User guide](02-user-guide/)** | [Commands](02-user-guide/commands.md) · [Configuration](02-user-guide/configuration.md) · [Persona](02-user-guide/persona.md) · [News](02-user-guide/news-system.md) · [Social integrations](02-user-guide/social-media.md) · [User profiling](02-user-guide/user-profiling.md) · [Dashboards](02-user-guide/dashboard.md) |
| **[Architecture](03-architecture/)** | [How Kaia works](03-architecture/how-she-works.md): a message start to finish, memory, speaking first · [Overview](03-architecture/overview.md): modules and the app context · [Retrieval](03-architecture/rag-system.md) · [Intelligence layer](03-architecture/intelligence-layer.md) · [GPU and VRAM](03-architecture/gpu-management.md) · [Strudel sets](03-architecture/strudel-sets.md) · [Records and the DJ booth](03-architecture/records-and-booth.md) ([what was tried](03-architecture/records-what-was-tried.md)) · [Art](03-architecture/art.md) · [Her avatar](03-architecture/avatar.md) · [Radio and the scanner](03-architecture/radio.md) · [Fine-tuning](03-architecture/fine-tuning.md): her persona LoRA, how it is judged, every run · [`utils/` reference](03-architecture/utils-reference.md) |
| **[Development](04-development/)** | [Testing](04-development/testing.md): markers, and the rules that keep a test out of live state · [Quality gate](04-development/quality-gate.md): lint, type ratchet, dependency audit |
| **[Maintenance](05-maintenance/)** | [Maintenance](05-maintenance/procedures.md): starting and stopping, the everyday tools |
| **[Troubleshooting](06-troubleshooting/)** | [Troubleshooting](06-troubleshooting/common-issues.md): by area, with the fix for each |
| **[Security](07-security/)** | [Security policy](../SECURITY.md): how to report a vulnerability privately · [X credentials](07-security/x-twikit-credentials.md) |
| **Her own computer** | [Setting up her Raspberry Pi](../tools/lab/README.md): written, waiting for the hardware. [The sheep farm](../tools/farm/README.md) on the other three: the same |
| **[Aethelgard](ttrpg/)** | [System](ttrpg/aethelgard_system.md): rules, formulas, classes, balance targets · [Lore](ttrpg/aethelgard_lore_bible.md) |
| **Planning** | [Roadmap](ROADMAP.md): what is open, with a decision on each · [Review ledger](audits/README.md): which files have been reviewed, and at which version |

The change history is `git log` (pull requests too, up to 21 Nov 2026). Operational audits that quote user
transcripts stay on the deployment machine (`docs/reports/`, git-ignored) and are not linked here.

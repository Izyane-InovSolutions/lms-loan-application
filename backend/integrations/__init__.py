"""Configuration from other systems: where each kind of loan configuration comes from, and how it is kept here.

Nothing in this package knows a vendor. A connection says how a system is reached, an adapter (providers/) how it
is spoken to, and a mapping which of its fields are which of ours. What is retrieved is checked, stored and approved
here first; applicants and officers are only ever served from this database (docs/integrations/ARCHITECTURE.md)."""

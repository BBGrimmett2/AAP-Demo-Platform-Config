# AAP Demo Platform Config

Configuration as Code (CaC) baseline for [AAP Demo](https://github.com/RedHatOfficial/aap-demo). This repository defines the base set of Ansible Automation Platform (AAP) objects that every AAP Demo deployment receives.

## Overview

The baseline is applied by the `infra.aap_configuration` dispatch role, which reads the variable files under `config/` and creates the corresponding objects in AAP. AAP Demo tooling runs the playbook and supplies the secrets. Users do not run it manually.

Addons, defined under [`addons/`](https://github.com/RedHatOfficial/aap-demo/tree/main/addons) in the AAP Demo repository, build on this baseline to create the AAP objects they require.

## Layering Model

Conventional CaC repositories use `dev`, `test`, and `prod` directories to layer environment-specific configuration over shared configuration. This repository applies the same pattern to addons:

| Conventional CaC     | This repository                             |
|----------------------|---------------------------------------------|
| Shared configuration | Baseline AAP configuration (`config/base/`) |
| Environment overlay  | Addon overlay (`config/<addon name>/`)      |

- **Baseline:** Objects required by all AAP Demo deployments, regardless of which addons are enabled. Defined in `config/base/`.
- **Addon overlay:** Each addon provides its own variable files in `config/<addon name>/`. The same playbook loads the baseline and the addon variables together to create the addon's objects.

## Repository Layout

```text
config/
├── base/             # Baseline objects
│   ├── controller/   # Credentials, execution environments
│   ├── eda/          # Credentials, decision environments
│   └── hub/          # Collection remote and repository, EE registry, EE image remotes
└── <addon name>/     # Addon overlay objects
inventory/        # Inventory for AAP Demo
playbooks/
└── aap_config.yml  # Applies configuration through the dispatch role
vault.yml.j2      # Secrets template, rendered by AAP Demo
collections/      # Required Ansible collections
```

## Playbook Behavior

`playbooks/aap_config.yml`:

1. Loads all variable files under `config/` (baseline and addon overlays) and the rendered secrets.
2. Calls the `infra.aap_configuration.dispatch` role for each object type that has data.
3. Creates EE remotes in automation hub through the hub API, because the dispatch role does not support remote registry references.

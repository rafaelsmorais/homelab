.DEFAULT_GOAL := help
PYTHON ?= python3
VENV ?= .venv
INVENTORY ?= local/hosts.yml
EXAMPLE := inventory/example.yml
export ANSIBLE_CONFIG := $(CURDIR)/ansible.cfg
export PATH := $(abspath $(VENV))/bin:$(PATH)
PLAY := "$(VENV)/bin/ansible-playbook"
RUN := $(PLAY) -i "$(INVENTORY)"
PLAYBOOKS := $(wildcard playbooks/*.yml)

.PHONY: help setup init check test syntax lint audit validate plan provision start plan-services provision-services start-services agents preview-agents verify

help:
	@printf '%s\n' \
	  'make setup               Install Ansible in .venv' \
	  'make init                Create INVENTORY if missing (defaults to local/hosts.yml)' \
	  'make check               Run tests, check syntax and validate the example inventory' \
	  'make test                Run local unit and integration tests' \
	  'make syntax              Check playbook syntax with the example inventory' \
	  'make lint                Check roles and playbooks with ansible-lint' \
	  'make audit               Check private paths and scan the Git index and history with Gitleaks' \
	  'make validate            Validate the local inventory and RAM budget' \
	  'make plan                Query Proxmox to preview provisioning for the agents group' \
	  'make provision           Provision agent VMs and leave new clones powered off' \
	  'make start               Apply the same configuration and start the agent VMs' \
	  'make preview-agents      Preview agent configuration over SSH' \
	  'make agents              Configure only the agents group over SSH' \
	  'make verify              Verify the installation on the agent VMs' \
	  'make plan-services       Preview provisioning for the optional services group' \
	  'make provision-services  Provision services infrastructure without guest logins' \
	  'make start-services      Provision and start services VMs without applications'

setup:
	$(PYTHON) -m venv "$(VENV)"
	"$(VENV)/bin/python" -m pip install -r requirements.txt

init:
	@set -eu; umask 077; dest="$(INVENTORY)"; \
	  if test -e "$$dest" || test -L "$$dest"; then echo 'Kept the existing inventory.'; \
	  else mkdir -p -- "$$(dirname -- "$$dest")"; set -C; cat $(EXAMPLE) > "$$dest"; \
	  printf 'Edit %s.\n' "$$dest"; fi

check: test syntax
	$(PLAY) -i $(EXAMPLE) playbooks/validate.yml

test:
	"$(VENV)/bin/python" -m unittest discover -s tests -v

syntax:
	@set -e; for playbook in $(PLAYBOOKS); do \
	  $(PLAY) -i $(EXAMPLE) --syntax-check "$$playbook"; done

lint:
	@test -x "$(VENV)/bin/ansible-lint" || { echo 'Install the dependencies from requirements-dev.txt in the virtual environment to run lint.' >&2; exit 1; }
	ANSIBLE_INVENTORY=$(EXAMPLE) ANSIBLE_LIBRARY="$(CURDIR)/roles/proxmox_vm/library" "$(VENV)/bin/ansible-lint" --offline

audit:
	@set -eu; ignored=$$(git ls-files --cached --ignored --exclude-per-directory=.gitignore); \
	  history=$$(git rev-list -1 --all --reflog --full-history -- local/ inventory/ ':!inventory/example.yml'); \
	  if test -n "$$ignored$$history"; then \
	    echo 'Check tracked ignored files and private operator paths in Git history.' >&2; exit 1; \
	  fi
	gitleaks git --config .gitleaks.toml --no-banner --redact=100 --pre-commit --staged .
	gitleaks git --config .gitleaks.toml --no-banner --redact=100 --log-opts="--all --reflog --full-history" .

validate:
	$(RUN) playbooks/validate.yml

plan provision start plan-services provision-services start-services:
	$(RUN) playbooks/provision.yml \
	  -e lab_target=$(if $(findstring -services,$@),services,agents) \
	  -e '{"pve_start":$(if $(filter start start-services,$@),true,false)}' \
	  $(if $(filter plan plan-services,$@),--check,)

agents preview-agents:
	$(RUN) playbooks/agents.yml $(if $(filter preview-agents,$@),--check,)

verify:
	$(RUN) playbooks/verify.yml

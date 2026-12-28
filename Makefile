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
	  'make setup               instalar o Ansible em .venv' \
	  'make init                copiar o exemplo para local/hosts.yml uma vez' \
	  'make check               executar testes locais e validar o exemplo' \
	  'make lint                conferir as roles e playbooks com ansible-lint' \
	  'make audit               verificar o índice e o histórico com Gitleaks' \
	  'make validate            validar o inventário local e o orçamento de RAM' \
	  'make plan                consultar o Proxmox para simular o grupo agents' \
	  'make provision           criar os clones de agentes desligados' \
	  'make start               aplicar a mesma configuração e ligar os agentes' \
	  'make preview-agents      simular a configuração por SSH' \
	  'make agents              configurar por SSH somente o grupo agents' \
	  'make verify              verificar a instalação nos agentes' \
	  'make plan-services       simular a estrutura opcional do grupo services' \
	  'make provision-services  criar somente a estrutura, sem login no convidado' \
	  'make start-services      ligar a VM de serviços, sem instalar aplicações'

setup:
	$(PYTHON) -m venv "$(VENV)"
	"$(VENV)/bin/python" -m pip install -r requirements.txt

init:
	@umask 077; mkdir -p local && { \
	  if test -e local/hosts.yml || test -L local/hosts.yml; then echo 'Inventário local preservado.'; \
	  else set -C; cat $(EXAMPLE) > local/hosts.yml && echo 'Edite local/hosts.yml.'; fi; }

check: test syntax
	$(PLAY) -i $(EXAMPLE) playbooks/validate.yml

test:
	"$(VENV)/bin/python" -m unittest discover -s tests -v

syntax:
	@set -e; for playbook in $(PLAYBOOKS); do \
	  $(PLAY) -i $(EXAMPLE) --syntax-check "$$playbook"; done

lint:
	ANSIBLE_INVENTORY=$(EXAMPLE) ANSIBLE_LIBRARY="$(CURDIR)/roles/proxmox_vm/library" ansible-lint --offline

audit:
	gitleaks git --no-banner --redact=100 --pre-commit --staged .
	gitleaks git --no-banner --redact=100 --log-opts="--all --reflog --full-history" .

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

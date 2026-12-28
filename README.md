# Homelab com Proxmox e Ansible

Crie uma VM Debian 13 para agentes a partir de um template Cloud-Init, instale o T3 Code sem desktop e reaplique a configuração por SSH. A segunda VM, de serviços, é opcional e termina no clone com CPU, RAM, disco, rede e acesso inicial. **Nenhuma aplicação é instalada nela.**

A VM de agentes requer CPU x86-64 com AVX2 visível no convidado. O controlador é uma estação Linux. Ele só precisa estar ligado ao consultar ou aplicar mudanças. A VM de agentes pode ser refeita a partir do inventário. Guarde projetos, históricos e perfis que deseja recuperar em cópias externas verificadas.

| Etapa | Onde roda | O que faz |
|---|---|---|
| Validar | Controlador | Confere nomes, IDs, destinos SSH, recursos e orçamento de RAM. |
| Provisionar | Controlador → API HTTPS do Proxmox | Faz clone completo, configura hardware e Cloud-Init. O clone nasce desligado. |
| Configurar | Controlador → SSH da VM de agentes | Aplica a base Debian, o T3, os provedores escolhidos e, opcionalmente, Hermes e Chromium. |
| Verificar | VM de agentes | Confere os binários, o serviço de usuário, o acesso HTTP local e a configuração opcional. |

## 1. Testar sem servidor

Com Python 3.12 a 3.14 com suporte a `venv` e `pip`, GNU Make e cliente OpenSSH, execute na raiz deste repositório.

```sh
make setup
make check
make init
```

A instalação usa [ansible-core](https://docs.ansible.com/projects/ansible-core/2.21/reference_appendices/release_and_maintenance.html) em `.venv/`, sem coleções Galaxy. O teste usa dados fictícios. O último comando copia [o exemplo](inventory/example.yml) para `local/hosts.yml` se ele ainda não existir. O Git ignora `local/`.

## 2. Preparar o inventário privado

1. Prepare [um template Debian 13 e as permissões da API](docs/proxmox.md). O nó, o armazenamento, as bridges e o firewall externo devem existir. O projeto não reinstala o hipervisor nem altera a rede de gestão.
2. No inventário local, informe a origem HTTPS do Proxmox, o nó, o ID do template, o armazenamento, a CA privada se necessária e o orçamento de memória. Use os limites de **todos os demais convidados** em `capacity_other_mib`.
3. Escolha VMIDs livres e nomes únicos. Em cada VM, ajuste CPU, RAM, disco, bridge ou VLAN, usuário e endereço SSH. Se a porta externa for diferente de 22, defina `ansible_port` nessa VM. O mesmo endereço pode ser usado com portas distintas. Com DHCP, reserve o endereço ou atualize `ansible_host` depois do primeiro boot. Remova o grupo `services` se só precisar de agentes.
4. Gere uma chave dedicada no controlador, ou indique no inventário os caminhos das suas chaves. Para criar uma nova chave, use `ssh-keygen -t ed25519 -f local/id_ed25519 -C homelab`. A API recebe somente a chave pública. A chave privada permanece no controlador.
5. Rode `make validate` e confira a capacidade real do nó. A [triagem opcional de LVM-thin](docs/operacao.md) também considera memória disponível e espaço físico.

## 3. Criar e ligar a VM de agentes

Em Bash, leia o token completo no formato `USUARIO@REALM!ID=SEGREDO` sem gravá-lo no histórico. Use um subshell para encerrar o acesso à API ao sair.

```bash
(
  set -e
  read -rs -p 'Token da API do Proxmox > ' PVE_API_TOKEN
  echo
  export PVE_API_TOKEN
  make plan
  read -r -p 'Após revisar o plano, digite aplicar para continuar > ' escolha
  [[ "$escolha" == aplicar ]] || exit 0
  make provision
)
```

`make plan` consulta a API em [check mode](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_checkmode.html). O controlador verifica o grupo solicitado antes de processar suas VMs uma por vez. A role recusa VMs preexistentes sem sua marca de gestão.

Com a VM ainda desligada, confira o isolamento da rede e o acesso de emergência pela console. Só então marque `pve_isolation_confirmed: true` no inventário para o convidado verificado. Repita o bloco com `make start` no lugar de `make provision`. O start também confere e aplica a configuração desejada. Ele termina quando o Proxmox confirma que a VM está ligada. Aguarde o boot do Debian e a disponibilidade do SSH antes de prosseguir.

Para a VM de serviços, use explicitamente `make plan-services`, `make provision-services` e, após revisar o isolamento, `make start-services`. O controlador não abre uma sessão SSH nessa VM.

## 4. Configurar os agentes

Confira a impressão digital SSH na console e confirme o primeiro acesso com a chave dedicada. Use o mesmo destino e porta definidos no inventário. A [verificação de chave de host](https://docs.ansible.com/projects/ansible/latest/inventory_guide/connection_details.html) permanece ativa. Se a chave tiver senha, adicione-a ao agente SSH local com `ssh-add local/id_ed25519`.

```sh
make preview-agents
make agents
make verify
```

O T3 escuta em `127.0.0.1:3773` como serviço do usuário. Conecte o cliente remoto por SSH. O inventário de exemplo instala **Codex, OpenCode e Antigravity**. Use `agent_tools_providers: []` para manter apenas o T3. Para incluir Hermes sob demanda, habilite `hermes_enabled`. Ative `hermes_chromium` junto se quiser navegar sem desktop. Autentique provedores na VM depois de verificar a instalação.

- [T3, provedores, versões e cache de arquivos](docs/ferramentas.md)
- [Hermes e Chromium opcionais](docs/hermes.md)
- [Operação, isolamento e reconstrução](docs/operacao.md)
- [Plano de implementação e critérios de aceite](docs/plano.md)

Reaplique `make agents` depois de alterar a seleção de ferramentas. Para manter ambientes separados, use `make INVENTORY=local/piloto/hosts.yml init` e repita o mesmo parâmetro nos comandos de validação e aplicação. Os caminhos com `inventory_dir` passam a usar a pasta desse arquivo. Execute `make help` para listar as ações disponíveis.

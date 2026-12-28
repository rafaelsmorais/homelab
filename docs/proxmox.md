# Provisionamento Debian no Proxmox VE

A role `proxmox_vm` usa a API HTTPS do Proxmox a partir do controlador Linux. Use `ansible-core` 2.20 ou superior e Python compatível com essa versão. A role usa apenas a biblioteca padrão do Python e o suporte a módulos do Ansible. O play deve selecionar um grupo do inventário (`agents` ou `services`) e usar `connection: local`, `gather_facts: false`, `serial: 1` e execução sem elevação de privilégios no controlador.

## Template, storage e rede

- Prepare um template QEMU Debian desligado em `pve_node`, com Cloud-Init NoCloud funcional, boot pelo disco `scsi0` e uma unidade Cloud-Init. Use uma única NIC em `net0`, sem trunks, e desative `onboot` e `autostart` no template. Use uma imagem de nuvem Debian confiável e preparada para primeiro boot. Use apenas o disco de sistema e a mídia Cloud-Init. A role recusa discos de dados, ISOs extras, `cipassword`, `cicustom`, argumentos QEMU adicionais, scripts, mapeamentos VirtioFS e dispositivos PCI, USB, paralelos ou seriais do host. A console serial em modo `socket` é permitida. [Cloud-Init no manual do Proxmox](https://pve.proxmox.com/pve-docs/chapter-qm.html#qm_cloud_init)
- Disponibilize `pve_storage` no mesmo nó, com suporte a imagens, clone completo e expansão. A API de conteúdo do storage deve informar o ID do proprietário dos volumes e o tamanho exato de `scsi0`. Use um backend que aceite o tamanho inteiro em GiB sem arredondamento adicional. A role compara os bytes do volume com `vm_disk_gib` e faz somente expansão com tamanho absoluto. O crescimento de partição e filesystem depende da imagem Debian, do Cloud-Init ou de manutenção dentro do convidado. [Armazenamento no manual do Proxmox](https://pve.proxmox.com/pve-docs/chapter-pvesm.html)
- Prepare previamente bridge, VLAN, DHCP ou IP estático, DNS e regras de isolamento. A role configura apenas a NIC da VM, mantendo seu modelo e MAC e ativando `firewall=1` em `net0`. Confirme as regras externas, a política efetiva nos níveis aplicáveis e o isolamento de redes de gestão e demais redes restritas, incluindo IPv6 se habilitado. `pve_isolation_confirmed: true` registra a confirmação do operador. O bit da NIC por si só não ativa nem comprova essas políticas. [Firewall no manual do Proxmox](https://pve.proxmox.com/pve-docs/chapter-pve-firewall.html)
- Reserve VMIDs e nomes antes do provisionamento. Execute um provisionador por vez e evite mudanças concorrentes nos guests, no template e nas ACLs. Mantenha os clones fora de HA e de automações externas de start. O Proxmox mede a disponibilidade do VMID no momento da consulta e protege a criação por VMID. As consultas de nomes em todo o cluster não oferecem uma reserva atômica. [API `nextid`](https://pve.proxmox.com/pve-docs/api-viewer/#/cluster/nextid), [implementação do clone](https://github.com/proxmox/qemu-server/blob/master/src/PVE/API2/Qemu.pm)

## Criar o primeiro template quando ainda não houver um

Se já houver um template compatível, pule esta seção. Em um nó novo com Proxmox instalado, escolha uma bridge isolada existente, armazenamento habilitado para imagens e um VMID livre. O exemplo abaixo é uma preparação administrativa única na console do nó. Os playbooks seguintes usam a API. O exemplo segue o [procedimento oficial de Cloud-Init](https://github.com/proxmox/pve-docs/blob/master/qm-cloud-init.adoc) com uma [imagem oficial do Debian](https://cloud.debian.org/images/cloud/trixie/latest/).

```bash
(
  set -euo pipefail
  template=9000
  storage=local-lvm
  bridge=vmbr10
  base=https://cloud.debian.org/images/cloud/trixie/latest
  image=debian-13-genericcloud-amd64.qcow2
  work=$(mktemp -d)
  trap 'rm -rf -- "$work"' EXIT
  cd "$work"
  curl -fSsL "$base/SHA512SUMS" -o SHA512SUMS
  curl -fSsL "$base/$image" -o "$image"
  awk -v file="$image" '$2 == file {print}' SHA512SUMS | sha512sum --check --strict -
  qm create "$template" --name debian-13-template --memory 2048 --onboot 0 \
    --ostype l26 --scsihw virtio-scsi-pci --net0 "virtio,bridge=$bridge,firewall=1"
  qm set "$template" --scsi0 "$storage:0,import-from=$work/$image"
  qm set "$template" --ide2 "$storage:cloudinit" --boot order=scsi0 --serial0 socket --vga serial0
  qm template "$template"
)
```

Não inicialize o template para configurar contas ou instalar aplicações. Verifique o ID e a configuração resultantes antes de usar. Se uma etapa após `qm create` falhar, preserve a máquina incompleta desligada e revise o estado pela console. O diretório `latest` do Debian muda ao longo do tempo. Para repetir uma imagem exata, mantenha a imagem e a soma verificada em armazenamento privado, ou use um diretório de versão específico do Debian.

O Proxmox [gera o campo `user` para `ciuser`](https://github.com/proxmox/qemu-server/blob/master/src/PVE/QemuServer/Cloudinit.pm). Em algumas versões do Cloud-Init ele produz um [status 2](https://docs.cloud-init.io/en/latest/explanation/return_codes.html) por obsolescência. A role aceita esse aviso específico quando o boot terminou e não há outros erros. Qualquer outro aviso exige inspeção.

## Inventário e credenciais

| Onde | Variáveis |
| --- | --- |
| Configuração do Proxmox | `pve_url` é a origem HTTPS, por exemplo `https://pve.example.invalid:8006`. `pve_node` é o nó. `pve_template_id` é o VMID inteiro do template. `pve_storage` é o storage de destino. |
| Arquivos do controlador | `pve_pubkey_file` aponta para um arquivo absoluto com uma única chave pública OpenSSH. `pve_ca_path` pode apontar para um bundle PEM absoluto adicional para a CA privada. A origem deve apresentar certificado válido para o hostname usado em `pve_url`. |
| Identidade da VM | `inventory_hostname` fornece o rótulo DNS simples da VM. `ansible_user` fornece o usuário do Cloud-Init. `vm_id` é o VMID inteiro reservado. |
| Hardware | `vm_cores`, `vm_memory_mib` e `vm_disk_gib` são inteiros YAML. A VM usa um socket. `vm_cpu` indica o modelo de CPU e tem padrão `host`. |
| Rede | `vm_bridge`, `vm_ipconfig` no formato `ip=dhcp` ou `ip=IPv4/CIDR,gw=IPv4`, e `vm_vlan` opcional como inteiro de 1 a 4094. A ausência de `vm_vlan` configura a NIC sem tag explícita. |
| Start | `pve_start` e `pve_isolation_confirmed` são booleanos YAML, ambos com padrão `false`. Ligue a VM pela role somente após a confirmação do isolamento e com os dois valores em `true`. |

Injete `PVE_API_TOKEN` no ambiente do processo Ansible a partir do armazenamento de segredos do operador. O valor completo tem o formato `USER@REALM!ID=SECRET`, com o prefixo de autenticação gerado pelo módulo. Use uma identidade dedicada e um token com separação de privilégios. Confira as permissões efetivas do usuário e do token. O controlador verifica a identidade do servidor via TLS e aceita respostas diretamente do endpoint configurado. A role envia somente a chave pública sem seu comentário ao Cloud-Init e define `ciupgrade=0` para desabilitar a atualização automática no primeiro boot. [API do Proxmox](https://pve.proxmox.com/wiki/Proxmox_VE_API), [tokens e permissões](https://pve.proxmox.com/pve-docs/chapter-pveum.html#pveum_tokens)

| Escopo | Privilégios usados |
| --- | --- |
| `/vms`, com propagação | `VM.Audit` para listar VMs e contêineres e consultar nomes atuais e pendentes. Garanta visibilidade de todos os guests, inclusive nos outros nós e onde existam ACLs específicas. Uma leitura indisponível interrompe o provisionamento. Esse privilégio permite que a identidade leia configurações de outros guests, então reserve-o à identidade do provisionador. |
| `/vms/<template>` | `VM.Clone`, além de `VM.Config.Disk` para que o storage exponha o volume de origem na consulta de conteúdo. |
| `/vms/<vm_id>` | `VM.Allocate`, `VM.Config.CPU`, `VM.Config.Memory`, `VM.Config.Network`, `VM.Config.Options`, `VM.Config.Cloudinit` e `VM.Config.Disk`. Conceda `VM.PowerMgmt` somente aos destinos autorizados para start. |
| `/storage/<storage>` | `Datastore.Audit` nos storages verificados e `Datastore.AllocateSpace` nos storages exigidos pelo clone e pela expansão. Inclua os storages do template usados pelo clone. |
| Bridges, vnets e VLANs aplicáveis | `SDN.Use` conforme o escopo de rede definido no Proxmox, inclusive a bridge herdada do template quando houver. |

As permissões de escrita devem ficar nos IDs reservados e nos recursos de storage e rede usados pela role. `VM.Allocate` também autoriza operações destrutivas na API nos IDs concedidos, embora a role não as invoque. O token acompanha as próprias tarefas pelo UPID. [Catálogo da API](https://pve.proxmox.com/pve-docs/api-viewer/), [permissões de volumes no código do Proxmox](https://github.com/proxmox/pve-storage/blob/master/src/PVE/Storage.pm), [tarefas do Proxmox](https://github.com/proxmox/pve-manager/blob/master/PVE/API2/Tasks.pm)

### Conferir a identidade de provisionamento

No ensaio em Proxmox VE 9.3.1, o controlador usou um usuário do realm `pve` e um token com separação de privilégios. Tanto o usuário quanto o token receberam as ACLs da tabela. O privilégio `VM.Audit` também foi mantido nos papéis específicos do template e dos destinos. Para bridges Linux locais sem VLAN, os caminhos usados foram `/sdn/zones/localnetwork/vmbr10` e `/sdn/zones/localnetwork/vmbr20`. Use os caminhos do seu ambiente. Inclua só os recursos que pretende usar.

Revise na administração do Proxmox as permissões efetivas do token nos caminhos citados. Guarde o segredo ao criá-lo em um cofre. Para usar a CA do cluster, obtenha `/etc/pve/pve-root-ca.pem` por um canal administrativo verificado, salve a cópia pública como `local/ca.crt` e habilite `pve_ca_path` no inventário. Use no endereço do Proxmox um nome ou IP que conste no certificado apresentado pela API.

## Execução e recuperação

1. Confira a capacidade do nó, as reservas de VMID e nome e as configurações de rede. Use `--check` para validar as leituras e prever ações. O check mode consulta a API real com o token e omite todas as escritas. Ele não testa as ACLs de escrita nem reserva capacidade.
2. O controlador confere o grupo completo antes do primeiro lote, inclusive as confirmações de isolamento para o start e a existência dos arquivos de chave pública e CA. As escritas são sequenciais e não formam uma transação. Um erro de API em uma VM pode deixar as anteriores já configuradas. Execute com `pve_start: false` para clonar e configurar a VM desligada. `onboot` permanece desativado. A descrição registra a identidade do clone e o estado da preparação. Preserve essa descrição como metadado de gestão. O start usa a VM já preparada quando solicitado posteriormente.
3. Se o Ansible falhar ou expirar durante uma tarefa, consulte o histórico do Proxmox. O clone, a expansão e o start devem terminar com `exitstatus=OK`. Aguarde a liberação de locks, corrija a causa da falha e reaplique. Um clone completo com a marca intacta pode retomar a configuração. Se o VMID estiver ocupado por uma VM sem a marca exata, ou por uma configuração temporária de clone, investigue manualmente antes de reutilizá-lo. A role nunca adota ou remove um guest nessas condições.
4. Em VM parada e gerenciada, a reaplicação pode ajustar CPU, RAM, autostart e expandir `scsi0`. Mudanças de rede, usuário e chave após a preparação exigem revisão e ajuste manual do inventário e do convidado. A role recusa configuração pendente, alterações de hardware com a VM ligada, troca de storage e redução de disco. Com `pve_start: false`, uma VM existente que já está ligada mantém seu estado. A role não executa tarefas por SSH nem instala serviços no convidado.

Para rodar os testes com API simulada, use `python -m unittest discover -s tests -p 'test_proxmox*.py'`. Os testes usam dados fictícios. O boot Debian, a conectividade e as ACLs efetivas precisam ser verificados no ambiente de implantação autorizado.

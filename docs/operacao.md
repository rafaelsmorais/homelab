# Operar e reconstruir o laboratório

## Limites de confiança

O controlador guarda o inventário, a chave SSH privada e o acesso à API. Execute os playbooks nessa estação. O token do Proxmox é necessário somente para os comandos de provisionamento e start. Limite sua duração e escopo. Evite salvar o valor em históricos, arquivos do repositório, logs, dados do Cloud-Init ou variáveis da VM. Para integração com um cofre, entregue o valor ao processo do controlador em `PVE_API_TOKEN`.

A conta de agentes pode usar `sudo` sem senha **dentro da própria VM**. Trate todo o conteúdo da máquina como acessível a qualquer agente que rode ali. Mantenha chaves administrativas, dados dos serviços, mounts da estação, sockets do host, encaminhamento do agente SSH e funções de roteador fora dessa VM. Use outra VM para projetos cujas credenciais precisem permanecer separadas.

Antes de ligar, verifique na camada externa ao convidado os bloqueios para as redes de gestão, demais VMs, estações e destinos internos, tanto em IPv4 quanto em IPv6. Autorize o SSH administrativo e as saídas necessárias para os repositórios e provedores selecionados. Teste a console do hipervisor como via de recuperação. Se usar uma VPN, reveja também as permissões dela. A opção `pve_isolation_confirmed` registra a revisão feita pelo operador para cada VM.

## Capacidade

`make validate` soma os limites de todas as VMs no inventário, inclusive a estrutura opcional de serviços. Calcula o saldo em MiB com a fórmula abaixo. Ajuste as três entradas globais em `all.vars` e remova o grupo opcional se não planeja reservar a memória dele.

```text
saldo = capacity_total_mib - capacity_reserve_mib - capacity_other_mib - soma(vm_memory_mib)
```

Use a memória total utilizável do nó. `capacity_reserve_mib` inclui o sistema do host, a virtualização e a margem desejada. Conte em `capacity_other_mib` somente os convidados fora do inventário. O playbook recusa um orçamento negativo. A simulação não mede pressão, swap, CPU, E/S ou uso instantâneo. Dimensione para os picos. Os 2560 MiB do exemplo permitiram testar a instalação numa VM isolada. Compilações, vários provedores ativos e abas do Chromium podem esgotar essa memória. Verifique `free -h` e `swapon --show` no convidado durante uma tarefa representativa. O projeto não cria swap.

### Medição opcional em um nó com LVM-thin

Para avaliar **um acréscimo** de recursos, execute uma cópia revisada do [script de leitura](../scripts/capacidade.py) no próprio nó como administrador. O comando abaixo usa nomes e limites de exemplo para uma VM adicional. Ajuste os valores para os convidados que ainda serão criados. Não conte novamente VMs já existentes.

```sh
python3 scripts/capacidade.py --node labnode --storage local-lvm \
  --memory-mib 2560 --disk-gib 48 --reserve-mib 2560 --margin-mib 512
```

A triagem consulta a configuração da API com `pvesh get`, o LVM com `lvs` e a RAM em `/proc/meminfo`. Considera o menor saldo entre a memória disponível menos a margem e a total menos a reserva e todos os convidados do nó, inclusive os parados. Desconta a nova RAM. Projeta o uso do pool com os discos adicionais totalmente escritos. O limiar padrão para essa projeção e para os metadados atuais é 80%, ajustável com `--pool-percent`.

| Código | Resultado |
|---|---|
| 0 | Triagem favorável. Validar a carga combinada, snapshots e crescimento dos volumes. |
| 1 | Saldo negativo ou limite do pool atingido. Rever o dimensionamento. |
| 2 | Argumentos, ambiente ou dados insuficientes. Conferir as condições locais. |

A projeção considera os blocos já alocados e o crescimento integral dos novos discos. Verifique separadamente o crescimento possível de volumes thin existentes e snapshots. Outros tipos de storage exigem análise própria. Este script é independente do provisionador e não exige conceder SSH do host ao Ansible.

## Acesso inicial e manutenção

1. Confira na console do clone o resultado de `cloud-init status --wait`, o nome curto em `hostname -s` e a impressão digital em `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`. A imagem precisa criar o usuário definido em `ansible_user`, com Python 3 e sudo sem senha. Use um template limpo, sem perfis ou chaves preexistentes.
2. Na estação, confirme que a impressão digital coincide no primeiro SSH. Para o exemplo, após trocar o endereço fictício pelo real, use `ssh -o IdentitiesOnly=yes -o ForwardAgent=no -i local/id_ed25519 agent@agents.example.invalid`. Verifique `sudo -kn id -u` na sessão. O retorno esperado é `0`.
3. Rode `make preview-agents`, `make agents` e `make verify`. A prévia prevê tarefas e não baixa pacotes. Uma conexão, as permissões do usuário e o Cloud-Init já devem estar funcionais. Execute a configuração completa novamente e procure `changed=0` no resumo.
4. Reinicie apenas o clone de teste numa janela apropriada, aguarde a inicialização e repita `make verify`. Confira a persistência do T3 sem uma sessão de usuário aberta. Para diagnóstico, use `systemctl --user status t3code.service` e `ss -ltn` na VM.
5. Conecte o T3 Desktop ao destino SSH. Para um cliente HTTP local, um túnel explícito pode usar `ssh -N -L 127.0.0.1:3773:127.0.0.1:3773 <alias-ssh>`. Preserve a autenticação do T3 e trate o pareamento como segredo. Evite publicar a porta na LAN.

Ao atualizar, altere as versões e os hashes dos artefatos juntos numa revisão. Teste em um clone descartável antes de aplicar na VM habitual. Os pacotes de sistema seguem os repositórios assinados do Debian. A instalação de ferramentas preserva gerações anteriores para não quebrar processos em andamento. Monitore o espaço em disco e reconstrua o clone quando necessário. A role de base não aplica atualizações gerais do sistema. Mantenha uma rotina separada de manutenção do Debian e do Proxmox.

## Reconstrução sem apagar a única cópia

- Guarde alterações não enviadas ao Git, projetos, conversas e configurações relevantes em backup externo protegido. Pare os processos que gravam nos dados ou use uma exportação consistente. Valide a restauração numa cópia isolada antes de depender dela. Os playbooks não fazem backup nem restauram dados pessoais.
- Para ensaiar do zero, crie outro inventário privado com VMID, nome e destino SSH novos. Conte a máquina antiga no orçamento de memória se ela coexistir com a nova. Use `make INVENTORY=local/recriacao.yml plan` e os mesmos alvos de provisionamento e configuração do guia inicial. Se faltar capacidade, ensaie em outro ambiente.
- Verifique a nova identidade SSH, reautentique provedores e restaure apenas dados revisados. Evite duplicar identidades de VPN ou sessões de agentes. Valide com uma tarefa descartável e compare os projetos com a cópia original antes de aposentar a VM antiga.
- Em caso de comprometimento, isole a VM externamente, revogue acessos expostos numa estação confiável e use identidades novas. Não restaure executáveis ou credenciais da máquina suspeita.

A remoção de uma VM é uma operação administrativa separada. Nenhum alvo do Makefile apaga convidados, reinstala o host, reinicia o nó ou modifica a configuração de aplicações da VM de serviços.

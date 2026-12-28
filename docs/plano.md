# Plano de implementação

## Resultado esperado

Uma estação Linux deve conseguir preparar e reconstruir uma VM de agentes em um nó Proxmox, usando somente um clone do repositório, um inventário privado, a chave SSH do operador e um token de provisionamento. A VM opcional de serviços termina em Debian com o acesso inicial do Cloud-Init. As aplicações e os dados dessa VM ficam fora do projeto.

## Roteiro e critérios de aceite

| Fase | Entrega | Como aceitar | Situação |
|---|---|---|---|
| 1. Inventário | Exemplo público e configuração privada por ambiente | `make init` preserva edições. `make validate` recusa VMIDs repetidos, grupos sobrepostos e déficits de RAM. | Implementada |
| 2. Infraestrutura | Clone completo, disco expansível, configuração de rede da VM e acesso por chave | `make plan` só lê a API. O clone fica desligado. A segunda aplicação não escreve. Uma VM alheia é recusada. | Testada em Proxmox VE 9.3.1 isolado |
| 3. Agentes | Dependências Debian, T3, CLIs selecionadas e Hermes opcional | `make agents`, `make verify`, uma segunda aplicação sem mudanças e uma verificação após novo boot. | Testada em Proxmox e KVM isolados |
| 4. Serviços | Somente a estrutura em grupo separado | `make provision-services` usa a API. A VM de serviços não aparece como alvo de `agents` ou `verify`. | Testada em Proxmox VE 9.3.1 isolado |
| 5. Piloto por ambiente | Um clone com ID livre, sem dados de produção | Validar no Proxmox de destino as ACLs, storage, Cloud-Init, rede e carga real. | Pendente por instalação |
| 6. Recuperação | Outro clone, novas identidades e recuperação de dados revisados | Demonstrar que os projetos e o estado necessário retornam de backup independente. Registrar tempo e eventuais passos manuais. | Ensaio com dados fictícios concluído. Validar os dados de cada instalação. |

## O que já foi testado

- Um clone limpo do Git passou pela instalação do controlador, pelos testes e pela criação e validação do inventário de exemplo.
- Um servidor HTTPS local simulou a API do Proxmox. O Ansible executou o plano, o clone, a reaplicação e o start em grupos separados. O teste também verificou a recusa de certificado desconhecido. O simulador cobre ainda respostas inválidas, falhas e tentativas de uma segunda VM sem autorização.
- Um nó Proxmox VE 9.3.1 em KVM aninhado executou o fluxo com um token de privilégios separados, a CA do cluster e LVM-thin. O teste criou um template Debian 13, fez clones completos em duas bridges isoladas, expandiu os discos para 48 e 32 GiB e confirmou que ambos permaneciam desligados até a etapa de start. O Ansible recusou o start sem confirmação de isolamento. A reaplicação de provisionamento e start de cada grupo terminou sem mudanças. O controlador não fez login nem instalou aplicações na VM de serviços. Os testes com VMID alheio, nome repetido e mudança de CPU com a VM ligada foram recusados pela role. O script de capacidade reconheceu os dois limites de memória e o uso do pool. Com um VMID fora das permissões de escrita do token, o plano funcionou e a aplicação recebeu HTTP 403 sem registrar alterações. O piloto no nó de destino continua necessário.
- Em VMs KVM descartáveis com Debian 13, a aplicação por SSH instalou o T3, os três provedores e os opcionais Hermes e Chromium. A reaplicação após novo boot, sem internet, terminou com `changed=0`. Ao remover um auxiliar do Codex, `make verify` detectou a ausência e `make agents` reparou a instalação a partir do cache. Perfis de teste foram preservados.
- O Hermes consultou o T3 pelo terminal com um modelo simulado localmente. O Chromium executou uma página local sem desktop. O Hermes manteve a restrição de [execução sem supervisão](hermes.md#chromium-opcional). As credenciais e sessões reais dos provedores ficam para o piloto.
- O ensaio de reconstrução partiu de um clone novo do Git, com a VM anterior preservada e desligada. A nova VM recebeu outro nome, VMID, endereço e chave SSH. Um backup externo de um projeto fictício foi restaurado manualmente e aberto no T3. O commit, uma alteração sem commit e um arquivo ainda fora do Git foram conferidos por estado e somas de verificação, inclusive após reaplicar o Ansible. Esse teste não cobre a restauração de credenciais ou históricos reais.

## Primeiro piloto no Proxmox de destino

1. **Preparação.** Confira o [template e as permissões](proxmox.md), a via de recuperação, o backup externo e a capacidade do nó. Reserve VMIDs sem reutilizar os de convidados em operação. Se faltar memória para coexistência com o ambiente antigo, faça o ensaio em outro nó.
2. **Ensaio do provisionamento.** Revise `make plan`, execute `make provision` e inspecione o clone desligado. Compare o hardware e o disco com o inventário. Repita `make plan` e espere a indicação de que não há mudanças.
3. **Isolamento.** Verifique regras externas à VM. Confirme o isolamento no inventário somente para o convidado revisado. Ligue com `make start`. Valide SSH e sudo pela conta esperada e confirme que as redes privadas não autorizadas permanecem inacessíveis. Interrompa o piloto diante de qualquer acesso inesperado.
4. **Configuração.** Execute a prévia e a instalação. Autentique os provedores desejados sem copiar perfis da estação. Em um repositório descartável, faça uma tarefa curta por provedor. Verifique o retorno do T3 após reboot e repita os testes com o controlador desconectado.
5. **Carga.** Comece com uma tarefa de código por vez. Meça inicialização, navegador, compilação e pico combinado. Observe RAM disponível, pressão de memória, swap, CPU, E/S e crescimento do armazenamento. Reduza a concorrência ou redimensione se houver degradação.
6. **VM de serviços opcional.** Só depois da validação anterior, execute os alvos com sufixo `-services`. Confira a ausência de automação dentro do guest e a independência da rede. Adicione aplicações em outro projeto, se desejar.
7. **Recuperação e transição.** Siga o [ensaio de reconstrução](operacao.md#reconstrução-sem-apagar-a-única-cópia). Preserve o caminho administrativo e qualquer função de rede preexistente até confirmar o substituto. Nenhuma etapa deste plano exige apagar uma VM para testar a nova.

Se houver erro, interrompa a transição. Confira o histórico de tarefas do Proxmox antes de tentar novamente. Preserve a VM anterior como caminho de retorno. Para desfazer uma versão de ferramenta, revise o commit funcional em um clone isolado antes de aplicá-lo. Voltar o código não recupera o conteúdo do disco.

## Manutenção do projeto

- Rode `make check` a cada alteração. Para o lint, instale `requirements-dev.txt` com `.venv/bin/python -m pip install -r requirements-dev.txt` e rode `make lint`.
- Os testes do controlador validam a sintaxe, dados sintéticos e uma API HTTPS em loopback com certificado temporário. O teste HTTPS usa o comando `openssl` e é sinalizado como ignorado quando ele não está instalado.
- Ao trocar uma versão, teste também um clone limpo com `make preview-agents`, `make agents` e `make verify`. Confira a ausência de novas instalações ou reinícios na segunda aplicação. Execute os mesmos testes depois de desligar e ligar o clone.
- Antes de compartilhar, confira `git diff --cached` e a identidade pública dos commits. Use `make audit` com [Gitleaks 8](https://github.com/gitleaks/gitleaks) no PATH para verificar o índice e o histórico local. O detector de segredos não identifica todos os dados pessoais. Revise manualmente nomes, endereços, logs e imagens. Mantenha inventários privados, chaves, credenciais, respostas da API e backups fora do histórico.

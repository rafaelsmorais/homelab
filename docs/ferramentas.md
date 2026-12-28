# Ferramentas de agentes no Debian 13

A role `agent_tools` instala o T3 Code headless e as CLIs selecionadas. Execute com ansible-core 2.20 ou superior, fatos coletados e conexão SSH como `ansible_user`, com sudo sem senha. A VM usa Debian 13 amd64 com AVX2 e requer Python 3, certificados CA, tar, gzip, ripgrep, iproute2, systemd e dbus-user-session. A configuração base precisa habilitar `loginctl enable-linger` para a conta SSH. Git é usado pelos provedores e pelo T3 para operar projetos.

```yaml
agent_tools_providers: [codex, opencode, antigravity]
agent_tools_cache_dir: ""
```

Esses são os valores padrão. Use `agent_tools_providers: []` para instalar só o T3. Ao retirar um provedor, a role remove seu atalho em `~/.local/bin` se apontar para o armazenamento gerenciado. As releases anteriores e os perfis de usuário permanecem disponíveis.

## Artefatos fixados

Com o cache vazio, a VM baixa os artefatos pelos endereços fixados na role. Para ensaio offline, indique em `agent_tools_cache_dir` o caminho absoluto de um diretório no **controlador Ansible**. Salve os arquivos originais com os nomes abaixo. São necessários apenas o tarball do T3 e os tarballs dos provedores selecionados.

| Ferramenta | Versão | Nome no cache | Artefato publicado |
| --- | --- | --- | --- |
| T3 Code | 0.1.18 | `t3.tar.gz` | [Release Linux x64](https://github.com/pingdotgg/t3code/releases/tag/v0.1.18) |
| Codex | 0.180.0 | `codex.tar.gz` | [`codex-package-x86_64-unknown-linux-musl.tar.gz`](https://github.com/openai/codex/releases/download/rust-v0.180.0/codex-package-x86_64-unknown-linux-musl.tar.gz) |
| OpenCode | 2.6.7 | `opencode.tar.gz` | [Pacote npm Linux x64](https://registry.npmjs.org/@opencode/cli-linux-x64/2.6.7) |
| Antigravity (`agy`) | 1.6.4 | `agy.tar.gz` | [Tarball Linux x64 publicado pelo Google](https://storage.googleapis.com/antigravity-public/antigravity-cli/1.6.4-4620199824064512/linux-x64/cli_linux_x64.tar.gz) |

O [manifesto da role](../roles/agent_tools/vars/main.yml) reúne URLs e SHA-256 dos tarballs, dos executáveis e dos arquivos que a role verifica. Para atualizar uma versão fixada, revise esses campos e o layout do novo pacote. A role confere o tarball no destino antes de extrair, valida os arquivos na área temporária e só então publica a release em `~/.local/share/agent-tools`. Os atalhos usam `~/.local/bin`. Os lançadores de `opencode` e `agy` desativam a atualização automática durante a execução.

O pacote completo do Codex preserva a estrutura oficial. A verificação cobre `codex-code-mode-host`, `codex-exec-server`, o `rg` fornecido, `bwrap` e `codex-voice-host`, além do binário principal. [Release oficial do Codex](https://github.com/openai/codex/releases/tag/rust-v0.180.0)

## Serviço e verificação

A role gerencia `t3code.service` no systemd do usuário e o habilita em `default.target`. O serviço inclui `~/.local/bin` no PATH e atende em `127.0.0.1:3773`, com LAN e Tailscale Serve desligados. A role gerencia `/etc/t3code/policy.json` para impor `limits.connect: false`. Somente a política de máquina é instalada com sudo. Use o túnel SSH para acesso remoto. [Serviço em segundo plano](https://t3.codes/docs/background-service) · [Acesso remoto](https://t3.codes/docs/remote-access)

Use a role completa para convergir e, em seguida, chame `tasks_from: verify.yml` com a mesma seleção de provedores. A verificação é de leitura e também pode ser repetida após o reboot. Ela confirma linger, unidade habilitada e ativa, versão do servidor, política carregada, bind TCP, resposta HTTP e integridade dos executáveis selecionados, sem abrir os perfis nem emitir credenciais. Em `--check`, a instalação sinaliza mudanças sem baixar tarballs, extrair ou reiniciar. A verificação de execução é pulada nesse modo. Ao atualizar o T3, confirme se o PID principal do systemd ainda é o executável que escuta na porta e publica o arquivo de estado. A verificação exige que os três coincidam.

Os dados do T3 continuam em `~/.t3`. As autenticações e configurações de provedores ficam a cargo do operador da VM. Instalar uma CLI só a disponibiliza no PATH do serviço. Faça login e configure o provedor desejado no ambiente remoto do T3. [Codex](https://t3.codes/docs/providers-codex) · [OpenCode](https://t3.codes/docs/providers-opencode) · [Antigravity](https://t3.codes/docs/providers-antigravity)

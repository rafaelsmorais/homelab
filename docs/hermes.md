# Hermes Agent na VM de agentes

A role [hermes](../roles/hermes/) instala o Hermes Agent 1.1.2 para o usuário SSH de uma VM descartável Debian 13 amd64. O comando fica em `~/.local/bin/hermes`, com o mesmo diretório no `PATH` dos processos que ele inicia. Assim, o terminal local do Hermes pode encontrar o CLI do T3 Code instalado na mesma conta. O playbook prepara somente o CLI e, por opção, o Chromium. A instalação dispensa desktop, configuração de canais, credenciais de modelo, abertura de portas e serviços persistentes do Hermes. [Release 1.1.2](https://github.com/NousResearch/hermes-agent/releases/tag/v1.1.2)

## Instalação

Use Ansible Core 2.20 ou mais novo com os módulos `ansible.builtin`, `gather_facts: true`, sem `become` global e com `ansible_user` no inventário. A VM deve ter o Python 3 de sistema para o Ansible e os utilitários Debian `bash`, `ca-certificates`, `curl`, `coreutils`, `tar`, `gzip` e `util-linux` (para `flock`). Para usar as ferramentas de terminal com o T3, prepare também o T3, Git e sua sessão de usuário na mesma conta. Para Chromium, a role usa o sudo sem senha só na tarefa do APT.

```yaml
- hosts: laboratorio
  gather_facts: true
  vars:
    hermes_enabled: true
    hermes_chromium: false
  tasks:
    - name: Instalar Hermes
      ansible.builtin.include_role:
        name: hermes
      when: hermes_enabled | bool
```

As duas opções têm valor padrão `false`. Uma execução com `--check` prevê a instalação sem baixar arquivos nem alterar a VM. Libere HTTPS para GitHub, PyPI e os respectivos servidores de arquivos na primeira instalação. Em redes restritas, o instalador aceita o proxy HTTPS da sessão do convidado. Configure o APT separadamente para o Chromium. Em reaplicações, o instalador reconhece a revisão já publicada e dispensa os downloads. A role recusa um `~/.local/bin/hermes` independente.

O launcher usa `~/.local/share/hermes-ansible/profile` como `HERMES_HOME` padrão e aceita um `HERMES_HOME` explicitamente fornecido na execução. O primeiro uso pode criar dados no perfil selecionado. A role não edita `~/.hermes`, arquivos de inicialização do shell ou arquivos de perfil e autenticação do T3. Desligar `hermes_enabled` suspende a aplicação da role. O ambiente e o perfil continuam disponíveis.

## Verificação isolada

Execute após a instalação com os mesmos valores de inventário, inclusive `hermes_chromium`. A inspeção roda também com `--check`. Ela valida o launcher, o selo da revisão, a versão do Python e importações representativas do ambiente. Com Chromium, também confere o executável e a configuração publicada. Nenhum processo do Hermes ou do navegador é iniciado durante a verificação, e as tarefas dispensam credenciais, escrita no perfil e rede externa.

```yaml
- hosts: laboratorio
  gather_facts: true
  tasks:
    - name: Verificar instalação do Hermes
      ansible.builtin.import_role:
        name: hermes
        tasks_from: verify.yml
```

## Execução sob demanda

Depois de configurar um provedor de modelos no perfil descartável por um meio autorizado, execute no diretório do projeto. Troque o caminho de exemplo pelo diretório real do projeto T3 na VM.

```sh
cd /caminho/do/projeto
"$HOME/.local/bin/hermes" chat --oneshot -q 'Use o terminal para rodar t3 thread list --project "$PWD" --json e resuma o resultado.'
```

A opção `--oneshot` encerra o cliente ao fim da consulta. Em um perfil sem gateway ativo ou instalado como serviço, o comando abre um gateway local de sessões com saída por inatividade. A execução do agente requer um provedor funcional. [CLI do Hermes](https://github.com/NousResearch/hermes-agent/blob/v1.1.2/apps/docs/content/en/user-guide/cli.mdx), [Gateway de sessões](https://github.com/NousResearch/hermes-agent/blob/v1.1.2/gateway/run_sessions_only.py)

## Chromium opcional

`hermes_chromium: true` instala `chromium` e `chromium-sandbox` via APT sem pacotes recomendados. O launcher seleciona `/usr/bin/chromium` e o modo headless por uma camada de configuração privada, usada quando a VM não tem a camada administrativa `/etc/hermes` nem um `HERMES_MANAGED_DIR` explícito. Se houver política administrativa, configure `browser.executable_path: /usr/bin/chromium` e `browser.headed: false` nela para fazer a mesma seleção. O Chromium local é aberto sob demanda e pode usar o sandbox do sistema. Para disponibilizar `browser_exec` numa sessão, habilite os conjuntos de ferramentas `browser` e `terminal`. Voltar a `hermes_chromium: false` retira a seleção do launcher e mantém os pacotes e arquivos no disco. O launcher desativa instalações automáticas pelo gerenciador interno do Hermes. [Pacote Chromium](https://packages.debian.org/trixie/chromium), [Configuração de navegador do Hermes](https://github.com/NousResearch/hermes-agent/blob/v1.1.2/apps/docs/content/en/user-guide/features/browser.md)

A disponibilidade do Chromium e a autorização para usar `browser_exec` são verificações separadas. No ensaio com o Hermes 1.1.2, o Chromium executou JavaScript sem desktop e o Hermes recusou `browser_exec` numa sessão sem supervisão, por permitir a execução de código Python local. Use uma sessão interativa para revisar a solicitação antes de aprová-la. A role mantém as proteções do Hermes.

## Reprodutibilidade

A revisão `d8778557d325ba4ad5c7da02ec9717c7e7b72e66`, o CPython 3.14.9 e o uv 0.13.5 são baixados como arquivos fixados por SHA-256. O uv instala a seleção base de wheels registrada no `uv.lock` dessa revisão, sem recompilar dependências ou resolver uma lista nova. O código da revisão é carregado diretamente pelo ambiente virtual. Extras, motores da TUI e ferramentas auxiliares do instalador upstream podem exigir dependências adicionais. Atualize os pinos juntos na role. A publicação de uma revisão nova mantém as gerações anteriores no disco para preservar os caminhos usados por processos em execução. [Pinos do Hermes](https://github.com/NousResearch/hermes-agent/blob/v1.1.2/pm/lock.json), [Lock e sincronização do uv](https://docs.astral.sh/uv/concepts/projects/sync/)

Os hashes fixos detectam um arquivo de origem regenerado com bytes diferentes. A reinstalação depende da disponibilidade dos arquivos remotos e dos wheels. Os pacotes do Debian seguem os índices assinados configurados na VM, com versões que podem mudar. Para repetir todos os bytes em outra data seria necessário guardar os artefatos e usar um snapshot do APT.

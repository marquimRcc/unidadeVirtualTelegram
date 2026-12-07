# TeleVault Desktop — arquitetura do novo projeto

## Visão do produto

TeleVault Desktop é o cliente multiplataforma para uma unidade virtual baseada no Telegram. O projeto terá dois backends selecionáveis:

- **Teldrive mode**: usa o Teldrive como núcleo de armazenamento, catálogo, API e rclone.
- **Telegram Forum mode**: usa um supergrupo privado com Fórum; cada tópico de primeiro nível aparece como uma pasta e cada documento é publicado dentro do tópico correspondente.

O TeleVault oferece configuração simples, backups, automações e montagem de uma unidade virtual. O projeto não deve misturar os catálogos: cada backend possui seu próprio adaptador e modelo de persistência.

## Princípios

1. Uma única fonte de verdade por backend; nunca manter dois catálogos para o mesmo mount.
2. O Teldrive mode usa a API do Teldrive e o rclone compatível.
3. O Telegram Forum mode usa MTProto/Bot API somente no adaptador do fórum.
4. O usuário pode usar a interface do backend e o mount sem perder consistência.
5. O modo offline trabalha apenas com fila local; não promete disponibilidade do Telegram.
6. Credenciais ficam no keyring do sistema ou em arquivo com permissões restritas.

## Componentes

```text
┌──────────────────────────────┐
│ TeleVault Desktop             │
│ GTK/Web UI + Agent            │
│ backup • schedules • watcher  │
└──────────────┬───────────────┘
               │ HTTPS / API key
┌──────────────▼───────────────┐
│ Backend selecionado           │
│ Teldrive API ou Forum API     │
│ catálogo • PostgreSQL         │
└──────────────┬───────────────┘
               │ MTProto / Bot API
┌──────────────▼───────────────┐
│ Telegram                     │
│ canais ou tópicos de fórum    │
└──────────────────────────────┘

TeleVault mount helper ──> rclone backend ──> Teldrive API ou Forum adapter
```

## Fluxos principais

### Primeiro uso

1. Usuário escolhe Teldrive mode ou Telegram Forum mode.
2. No Teldrive mode, informa URL e API key; no Forum mode, escolhe um supergrupo privado com Fórum.
3. TeleVault verifica conectividade, permissões e o adaptador de mount.
4. Cria um perfil de mount e oferece `~/TeleVault`, `/mnt/televault` ou uma letra no Windows.
5. Executa uma listagem inicial para validar a conexão.

### Telegram Forum mode

1. O root do mount representa um supergrupo configurado como Fórum.
2. Cada tópico de primeiro nível aparece como diretório.
3. Ao criar uma pasta, o adaptador cria o tópico correspondente, se necessário.
4. Ao copiar um arquivo, o adaptador envia um documento para o tópico.
5. O banco registra `chat_id`, `topic_id`, `message_id`, caminho lógico, nome, tamanho e hash.
6. Telegram não oferece sub-tópicos; subpastas ficam como caminhos lógicos no catálogo ou como nomes hierárquicos.

O canal comum não deve ser tratado como filesystem. Para mapeamento visual de pastas, o alvo é um supergrupo privado com Fórum e o usuário/bot precisa de `manage_topics`.

### Backup automático

1. Usuário seleciona uma pasta local e um destino lógico do backend escolhido.
2. Agente local gera um job idempotente.
3. No Teldrive mode, o upload usa `rclone copy`; no Forum mode, usa o adaptador Telegram Forum.
4. O job registra arquivos, duração, bytes, erros e próxima tentativa.
5. `inotify` apenas agenda uma nova execução; não envia cada evento individualmente.

### Unidade virtual

```bash
rclone mount teldrive:/Documentos ~/TeleVault/Documentos --vfs-cache-mode full --vfs-cache-max-size 20G --vfs-cache-max-age 24h
```

O caminho é uma pasta lógica do Teldrive. O canal Telegram é detalhe de armazenamento e não deve ser tratado como diretório pelo cliente.

## Modelo mínimo de dados local

- `profiles`: nome, api_host, referência da credencial, ativo.
- `mounts`: perfil, remote_path, mount_path, cache_mode, status.
- `backup_jobs`: origem, destino, schedule, watcher, estado, última execução.
- `run_history`: job, início, fim, bytes, arquivos, erro.
- `agent_state`: versão de schema e checkpoints de fila.
- `forum_topics`: backend, chat_id, topic_id, path, title, estado.
- `forum_files`: topic_id, message_id, path, name, size, hash, mime_type.

No Teldrive mode, o banco local não armazena a lista completa de arquivos remotos. No Forum mode, ele precisa armazenar o índice mínimo para reconstruir caminhos e tópicos sem varrer todo o histórico do Telegram a cada operação.

## Contratos de integração

### API do Teldrive

- saúde e versão;
- listar/criar pastas;
- listar arquivos recentes;
- criar chave API;
- iniciar importação de diretório;
- consultar tasks;
- obter estatísticas.

### Telegram Forum adapter

- listar e buscar tópicos;
- criar, renomear e fechar tópicos;
- listar documentos por `topic_id`;
- enviar e baixar mídia por `message_id`;
- detectar mensagens removidas;
- normalizar nomes e caminhos;
- recuperar após falhas sem duplicar uploads.

### rclone

- `rclone lsf remote:path` para health check;
- `rclone copy origem remote:path` para backup;
- `rclone mount remote:path mountpoint` para FUSE;
- `rclone about remote:` para capacidade;
- `rclone size remote:path` para métricas.

## Segurança

- bind local por padrão;
- API key fora do banco, usando Secret Service/libsecret quando disponível;
- armazenar somente a credencial necessária para o backend selecionado;
- `chmod 600` nos arquivos de configuração;
- permitir somente diretórios explicitamente selecionados;
- confirmação para `sync --delete` e desmontagem com processos ativos;
- logs sem tokens, API keys ou caminhos sensíveis.

## Roadmap técnico

### MVP 1 — Forum mode mínimo

- um supergrupo privado com Fórum;
- tópicos de primeiro nível como diretórios;
- upload/download de documentos;
- catálogo local;
- mount Linux;
- protótipo Windows.

### MVP 2 — conexão Teldrive

- dashboard local;
- perfil Teldrive;
- health check;
- mount manual e unidade systemd;
- backup manual via rclone;
- histórico local.

### MVP 3 — automação

- schedules;
- watcher inotify;
- retry e pausa;
- notificações desktop;
- empacotamento AppImage/RPM.

### MVP 4 — integração profunda

- tasks/imports do Teldrive;
- múltiplos perfis;
- wizard de migração de canais existentes;
- modo headless para servidor.

## Estrutura sugerida do repositório

```text
televault-desktop/
├── apps/ui/                 # interface local
├── apps/agent/              # watcher, schedules e jobs
├── packages/teldrive-client/
├── packages/rclone-runner/
├── packages/domain/
├── packaging/systemd/
├── packaging/appimage/
├── packaging/rpm/
├── docs/
└── tests/
```

## Critério de sucesso

Um usuário Linux consegue informar URL e API key, montar `/mnt/televault`, selecionar `~/Documentos`, agendar um backup para `Teldrive:/Backups/Documentos` e acompanhar o histórico sem conhecer PostgreSQL, Telethon ou a configuração interna dos canais Telegram.


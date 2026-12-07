# TeleVault Desktop — arquitetura do novo projeto

## Visão do produto

TeleVault Desktop é um cliente Linux para o Teldrive. Ele não implementa outro catálogo de arquivos nem grava diretamente no Telegram. O Teldrive continua sendo o núcleo de armazenamento; o TeleVault oferece configuração simples, backups, automações e montagem de uma unidade virtual.

## Princípios

1. Uma única fonte de verdade: catálogo, pastas virtuais, compartilhamento e lixeira pertencem ao Teldrive.
2. O TeleVault usa a API do Teldrive e o rclone compatível, sem duplicar Telethon/MTProto.
3. O usuário pode usar a interface web do Teldrive e o mount Linux sem perder consistência.
4. O modo offline trabalha apenas com fila local; não promete disponibilidade do Telegram.
5. Credenciais ficam no keyring do sistema ou em arquivo com permissões restritas.

## Componentes

```text
┌──────────────────────────────┐
│ TeleVault Desktop             │
│ GTK/Web UI + Agent            │
│ backup • schedules • watcher  │
└──────────────┬───────────────┘
               │ HTTPS / API key
┌──────────────▼───────────────┐
│ Teldrive                     │
│ API • web UI • workers        │
│ catálogo • PostgreSQL         │
└──────────────┬───────────────┘
               │ MTProto
┌──────────────▼───────────────┐
│ Telegram                     │
│ canais de armazenamento       │
└──────────────────────────────┘

TeleVault mount helper ──> rclone fork Teldrive ──> Teldrive API
```

## Fluxos principais

### Primeiro uso

1. Usuário informa URL do Teldrive e uma API key.
2. TeleVault verifica `rclone help backend teldrive`, conectividade e permissões.
3. Cria um perfil de mount e oferece `~/TeleVault` ou `/mnt/televault`.
4. Executa `rclone lsf` para validar a conexão.

### Backup automático

1. Usuário seleciona uma pasta local e uma pasta lógica do Teldrive.
2. Agente local gera um job idempotente.
3. Upload usa `rclone copy`, com concorrência conservadora.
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

O banco local não armazena a lista completa de arquivos remotos. Essa responsabilidade permanece no Teldrive.

## Contratos de integração

### API do Teldrive

- saúde e versão;
- listar/criar pastas;
- listar arquivos recentes;
- criar chave API;
- iniciar importação de diretório;
- consultar tasks;
- obter estatísticas.

### rclone

- `rclone lsf remote:path` para health check;
- `rclone copy origem remote:path` para backup;
- `rclone mount remote:path mountpoint` para FUSE;
- `rclone about remote:` para capacidade;
- `rclone size remote:path` para métricas.

## Segurança

- bind local por padrão;
- API key fora do banco, usando Secret Service/libsecret quando disponível;
- nunca salvar sessão Telegram no TeleVault;
- `chmod 600` nos arquivos de configuração;
- permitir somente diretórios explicitamente selecionados;
- confirmação para `sync --delete` e desmontagem com processos ativos;
- logs sem tokens, API keys ou caminhos sensíveis.

## Roadmap técnico

### MVP 1 — conexão

- dashboard local;
- perfil Teldrive;
- health check;
- mount manual e unidade systemd;
- backup manual via rclone;
- histórico local.

### MVP 2 — automação

- schedules;
- watcher inotify;
- retry e pausa;
- notificações desktop;
- empacotamento AppImage/RPM.

### MVP 3 — integração profunda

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


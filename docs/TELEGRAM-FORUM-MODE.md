# Telegram Forum mode

## Decisão

O modo Fórum usa um **supergrupo privado com Fórum habilitado**. Um canal Telegram comum não possui pastas ou tópicos equivalentes aos mostrados no aplicativo.

## Mapeamento

```text
T:\Games                  → tópico "Games"
T:\Fotos                  → tópico "Fotos"
T:\Projetos\Site          → caminho lógico no catálogo
T:\Games\zelda.zip       → documento enviado no tópico "Games"
```

O tópico é identificado pelo `topic_id`, nunca apenas pelo título. O título pode ser alterado e pode haver colisões.

## Subpastas

Tópicos não são hierárquicos. O MVP mantém subpastas como `relative_path` no catálogo:

```text
chat_id | topic_id | relative_path              | message_id
...     | 42       | Projetos/Site/index.html   | 991
```

Uma alternativa futura é criar nomes hierárquicos como `Projetos / Site`, mas isso pode gerar muitos tópicos.

## Modelo de dados

```text
forum_profiles
- id
- chat_id
- title
- auth_kind          # user | bot

forum_topics
- id
- profile_id
- topic_id
- title
- logical_path
- state

forum_files
- id
- topic_id
- message_id
- relative_path
- filename
- size_bytes
- mime_type
- hash_blake3
- telegram_date
- deleted_at
```

## Permissões

O usuário ou bot precisa estar no supergrupo e ter permissão para gerenciar tópicos. Para o Bot API, isso corresponde a `can_manage_topics`; com MTProto, a conta precisa de `manage_topics`.

## Operações do filesystem

| Operação local | Operação Telegram |
|---|---|
| `mkdir Games` | `messages.createForumTopic` |
| listar `/` | `messages.getForumTopics` |
| escrever arquivo | enviar documento no tópico |
| ler arquivo | baixar documento por `message_id` |
| renomear pasta | editar título do tópico |
| renomear arquivo | atualizar metadado no catálogo |
| apagar arquivo | apagar mensagem e marcar catálogo |
| mover arquivo | atualizar `relative_path` ou reenviar |

## Limites e decisões

- o Telegram é remoto e tem latência;
- o catálogo local é obrigatório para não varrer o histórico inteiro;
- uploads devem ser idempotentes e usar hash para evitar duplicação;
- exclusões precisam de confirmação;
- o mount deve usar cache VFS;
- a versão inicial deve evitar `sync --delete`;
- arquivos grandes podem ser divididos pelo cliente em partes, mas o catálogo deve expor um único arquivo lógico.
- `remote_id` preserva `message_id:file_id` no Bot API, permitindo download e exclusão sem varrer o histórico;
- toda operação remota usa `operation_id` para retomar uploads sem duplicar mensagens;
- mudanças remotas são reconciliadas periodicamente e divergências são registradas no catálogo.

## Implementação recomendada

Criar um adaptador `TelegramForumBackend` com a mesma interface abstrata usada pelo `TeldriveBackend`:

```text
Backend
├── list(path)
├── stat(path)
├── mkdir(path)
├── open_read(path)
├── open_write(path)
├── rename(source, target)
└── remove(path)
```

O mount Linux usa FUSE e o mount Windows usa WinFsp. O TeleVault controla o ciclo de vida, cache, logs, reconexão e jobs; o backend controla a semântica Telegram.


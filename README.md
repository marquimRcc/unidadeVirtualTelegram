# Unidade Virtual Telegram

Projeto inicial para uma unidade virtual que mapeia um supergrupo Telegram com Fórum para diretórios e arquivos do sistema operacional.

## Visão

O produto será o TeleVault Desktop, com dois modos:

- **Teldrive mode**: usa o Teldrive como backend de nuvem pessoal, com catálogo, API e rclone.
- **Telegram Forum mode**: mapeia tópicos de um supergrupo Telegram para pastas virtuais e documentos para arquivos.

## Estado atual

O cliente desktop Linux permite entrar numa conta Telegram por telefone e código OTP,
escolher um supergrupo com Fórum e montar esse drive numa pasta local. O drive expõe
tópicos como diretórios e documentos de cada tópico como arquivos. A autenticação usa
MTProto/Telethon; o token de bot não é necessário.

Também estão implementados o catálogo SQLite local, o núcleo de operações, instalação
por usuário e os adaptadores iniciais para Teldrive e Bot API. O modo Teldrive não faz
parte do fluxo do cliente desktop ainda.

## Arquivos

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — arquitetura, componentes, contratos, segurança e roadmap.
- [`docs/televault-prototype.html`](docs/televault-prototype.html) — protótipo local, sem backend, para explorar a experiência.
- [`docs/design-options/index.html`](docs/design-options/index.html) — galeria com cinco propostas visuais independentes para o novo layout.
- [`src/televault/`](src/televault/) — núcleo local executável em Python.
- [`src/televault/desktop.py`](src/televault/desktop.py) — assistente desktop Linux.
- [`src/televault/fuse_filesystem.py`](src/televault/fuse_filesystem.py) — filesystem FUSE para Fórum Telegram.
- [`tests/`](tests/) — testes do catálogo, fila, reconciliador e credenciais.

## Executar o núcleo

Para comparar os cinco temas, abra `docs/design-options/index.html` no navegador e selecione uma opção. Os protótipos são somente visuais; o app real permanece inalterado até a escolha do tema.

```bash
PYTHONPATH=src python3 -m televault demo
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Instalar no Regata OS 26

```bash
chmod +x packaging/regataos-install.sh
./packaging/regataos-install.sh
televault desktop
```

Na primeira execução, informe o API ID/hash obtidos em [my.telegram.org](https://my.telegram.org),
o telefone com código do país e o código enviado pelo Telegram. Se a conta usa senha
de duas etapas, informe-a na tela. Em seguida escolha o supergrupo de Fórum e uma pasta
vazia para montar o drive. A pasta é criada se necessário; arquivos existentes não são
ocultados acidentalmente.
Para criar tópicos, sua conta precisa ter permissão de gerenciar tópicos no grupo.

No mount, criar uma pasta na raiz cria um tópico do Fórum; criar/copiar um arquivo para
uma pasta envia um documento ao tópico; abrir um arquivo baixa e mantém uma cópia no
cache local; apagar um arquivo apaga a mensagem no Telegram. Renomear arquivos e
remover tópicos não são suportados pelo MVP. Mantenha o aplicativo aberto enquanto
usa o mount e use **Desmontar** antes de sair.

## Próximo marco técnico

Próximos marcos: validação com conta real, retomada de uploads interrompidos, ajustes
de expiração do cache, operações de renomeação/movimentação, integração do catálogo
SQLite, execução headless e suporte Windows/WinFsp.

## Decisão importante

Um canal Telegram comum não possui pastas reais. Para mapear pastas diretamente, o alvo deve ser um **supergrupo privado com Fórum habilitado**. Tópicos são planos; subpastas serão mantidas como caminhos lógicos no catálogo ou como nomes hierárquicos.


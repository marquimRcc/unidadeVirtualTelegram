# Unidade Virtual Telegram

Projeto inicial para uma unidade virtual que mapeia um supergrupo Telegram com Fórum para diretórios e arquivos do sistema operacional.

## Visão

O produto será o TeleVault Desktop, com dois modos:

- **Teldrive mode**: usa o Teldrive como backend de nuvem pessoal, com catálogo, API e rclone.
- **Telegram Forum mode**: mapeia tópicos de um supergrupo Telegram para pastas virtuais e documentos para arquivos.

## Estado atual

O cliente desktop Linux permite entrar numa conta Telegram por telefone e código OTP,
escolher um supergrupo com Fórum e montar esse drive numa pasta local. A cópia de arquivos
é local-first: o FUSE grava primeiro num spool local persistente e retorna sem esperar a
rede; um worker separado envia a fila ao Telegram em segundo plano. A autenticação usa
MTProto/Telethon; o token de bot não é necessário.

Também estão implementados o catálogo SQLite local, o núcleo de operações, instalação
por usuário e os adaptadores iniciais para Teldrive e Bot API. O modo Teldrive não faz
parte do fluxo do cliente desktop ainda.

## Arquivos

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — arquitetura, componentes, contratos, segurança e roadmap.
- [`docs/televault-prototype.html`](docs/televault-prototype.html) — protótipo local, sem backend, para explorar a experiência.
- [`docs/design-options/index.html`](docs/design-options/index.html) — galeria das cinco propostas visuais; a opção 1 (Arctic Workspace) foi aplicada ao cliente desktop.
- [`src/televault/`](src/televault/) — núcleo local executável em Python.
- [`src/televault/desktop.py`](src/televault/desktop.py) — assistente desktop Linux.
- [`src/televault/fuse_filesystem.py`](src/televault/fuse_filesystem.py) — filesystem FUSE para Fórum Telegram.
- [`tests/`](tests/) — testes do catálogo, fila, reconciliador e credenciais.

## Executar o núcleo

Para executar a interface diretamente deste checkout:

```bash
PYTHONPATH=src python3 -m televault.desktop
```

Para rever as cinco propostas visuais, abra `docs/design-options/index.html` no navegador. Os HTMLs continuam sendo protótipos de referência; o assistente desktop agora usa o tema claro Arctic e conduz a configuração em três etapas: conta, supergrupo e pasta local.

`fusepy` e Telethon são dependências de execução declaradas no projeto e instaladas
automaticamente pelo instalador do Regata OS. Para preparar um ambiente de desenvolvimento
com o executor dos testes:

```bash
python3 -m pip install -e '.[test]'
PYTHONPATH=src python3 -m televault demo
python3 -m pytest
```

O extra `test` instala o pytest sem incluí-lo na instalação normal do aplicativo.

## Instalar no Regata OS 26

```bash
chmod +x packaging/regataos-install.sh
./packaging/regataos-install.sh
televault desktop
```

Na primeira execução, informe o API ID/hash obtidos em [my.telegram.org](https://my.telegram.org)
e o telefone com código do país. O código de login e, quando solicitado, a senha de
duas etapas aparecem apenas nas etapas necessárias. Depois escolha o supergrupo de Fórum
e uma pasta vazia para montar o drive. A pasta é criada se necessário; arquivos existentes
não são ocultados acidentalmente. Ao montar pela primeira vez, o TeleVault habilita seu
serviço `systemd --user`, que passa a ser dono da sessão Telegram, do mount e da fila de
uploads. O serviço monta novamente no próximo login.

**Não crie nem adicione um bot:** o cliente desktop entra usando sua própria conta Telegram.
O grupo precisa ser privado e ter **Tópicos** ativados. Se o grupo não aparecer, o app
mostra o que falta; no Telegram, abra **Editar grupo → Tipo de grupo → Privado**, ative
**Tópicos**, salve e use **Atualizar lista** no TeleVault.
Para criar tópicos, sua conta precisa ter permissão de gerenciar tópicos no grupo.

No mount, criar uma pasta na raiz cria um tópico do Fórum. Arquivos copiados são gravados
primeiro no spool local e ficam disponíveis no drive enquanto aguardam o upload; falhas
de rede são repetidas automaticamente e os dados permanecem locais para nova tentativa.
Abrir arquivos remotos baixa uma cópia para o cache. Renomear arquivos no mesmo tópico é
suportado; mover entre tópicos e remover tópicos ainda não é. Apagar um arquivo pendente
cancela o upload; apagar um arquivo enviado remove a mensagem no Telegram.

O ícone do systray permite abrir a janela, montar/desmontar o drive, sincronizar agora,
abrir a pasta montada e acessar diretamente a aba de uploads, além de pausar/retomar
uploads e parar o serviço. Fechar a janela a oculta no systray; sair do systray não
desmonta nem interrompe o serviço. A pasta montada e os uploads continuam
ativos sem a janela principal. A aba **Uploads e sincronização** mostra arquivos na fila,
envios ativos com percentual e taxa em tempo real, falhas e os 50 envios concluídos mais
recentes. O status também pode ser consultado no terminal com
`televault service-control uploads`.

## Próximo marco técnico

Próximos marcos: validação com conta real, notificações e retry/cancelamento individual,
ajustes de expiração do cache, integração do catálogo SQLite, suporte a mais operações de
movimentação e suporte Windows/WinFsp.

## Decisão importante

Um canal Telegram comum não possui pastas reais. Para mapear pastas diretamente, o alvo deve ser um **supergrupo privado com Fórum habilitado**. Tópicos são planos; subpastas serão mantidas como caminhos lógicos no catálogo ou como nomes hierárquicos.


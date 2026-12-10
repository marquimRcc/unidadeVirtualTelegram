# Unidade Virtual Telegram

Projeto inicial para uma unidade virtual que mapeia um supergrupo Telegram com Fórum para diretórios e arquivos do sistema operacional.

## Visão

O produto será o TeleVault Desktop, com dois modos:

- **Teldrive mode**: usa o Teldrive como backend de nuvem pessoal, com catálogo, API e rclone.
- **Telegram Forum mode**: mapeia tópicos de um supergrupo Telegram para pastas virtuais e documentos para arquivos.

## Estado atual

O repositório contém a arquitetura, um protótipo navegável e o núcleo executável do MVP:

- catálogo SQLite local, com WAL e transações;
- contrato único de backend para montagem e catálogo;
- fila de operações idempotente e histórico de execuções;
- adaptadores de Telegram Forum, Teldrive e backend local de testes;
- reconciliador periódico para adicionar, atualizar ou marcar arquivos removidos;
- watcher com coalescing e debounce;
- verificações de capacidades para FUSE/WinFsp/rclone;
- credenciais fora do banco, em arquivos com permissão `0600`.

Telegram real, FUSE/WinFsp e rclone continuam dependentes de configuração e são isolados dos componentes de domínio.

## Arquivos

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — arquitetura, componentes, contratos, segurança e roadmap.
- [`docs/televault-prototype.html`](docs/televault-prototype.html) — protótipo local, sem backend, para explorar a experiência.
- [`src/televault/`](src/televault/) — núcleo local executável em Python.
- [`tests/`](tests/) — testes do catálogo, fila, reconciliador e credenciais.

## Executar o núcleo

```bash
PYTHONPATH=src python3 -m televault demo
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Instalar no Regata OS 26

```bash
chmod +x packaging/regataos-install.sh
./packaging/regataos-install.sh
chmod 600 ~/.config/televault/environment
cat > ~/.config/televault/environment <<'EOF'
TELEVAULT_BOT_TOKEN=123456789:seu-token
TELEVAULT_CHAT_ID=-1001234567890
EOF
systemctl --user daemon-reload
systemctl --user enable --now televault.service
```

Adicione primeiro os tópicos existentes ao catálogo. Use o `topic_id` mostrado pelo
cliente Telegram ou obtido no `message_thread_id` dos tópicos:

```bash
televault telegram add-topic /Documentos Documentos --topic-id 42 --chat-id -1001234567890
televault telegram upload ~/arquivo.pdf /Documentos/arquivo.pdf --chat-id -1001234567890
televault telegram download /Documentos/arquivo.pdf ~/arquivo-baixado.pdf --chat-id -1001234567890
televault telegram list
```

## Próximo marco técnico

Implementar o MVP do modo Telegram Forum:

1. autenticar uma conta Telegram ou bot;
2. listar tópicos de um supergrupo com Fórum;
3. expor tópicos como diretórios;
4. enviar e baixar documentos por tópico;
5. persistir o catálogo e os caminhos lógicos;
6. montar no Linux via FUSE e no Windows via WinFsp.

## Decisão importante

Um canal Telegram comum não possui pastas reais. Para mapear pastas diretamente, o alvo deve ser um **supergrupo privado com Fórum habilitado**. Tópicos são planos; subpastas serão mantidas como caminhos lógicos no catálogo ou como nomes hierárquicos.


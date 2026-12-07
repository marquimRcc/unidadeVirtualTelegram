# Unidade Virtual Telegram

Projeto inicial para uma unidade virtual que mapeia um supergrupo Telegram com Fórum para diretórios e arquivos do sistema operacional.

## Visão

O produto será o TeleVault Desktop, com dois modos:

- **Teldrive mode**: usa o Teldrive como backend de nuvem pessoal, com catálogo, API e rclone.
- **Telegram Forum mode**: mapeia tópicos de um supergrupo Telegram para pastas virtuais e documentos para arquivos.

## Estado atual

Este commit registra a arquitetura, as decisões de produto e um protótipo navegável. Ainda não há integração real com Telegram, FUSE, WinFsp ou rclone.

## Arquivos

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — arquitetura, componentes, contratos, segurança e roadmap.
- [`docs/televault-prototype.html`](docs/televault-prototype.html) — protótipo local, sem backend, para explorar a experiência.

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


# Blackjack + Phoenix Link

Play Blackjack and Phoenix Link: Confucius Say on one M5Stack StickS3.

**[Install in your browser](https://xn--sg8hhb.ws/flasher/?project=blackjack-phoenix-link)** · [Download firmware](https://github.com/xberenguer/blackjack-phoenix-link/releases/latest) · [Installation guide](INSTALL.md)

<img src="media/selector.png" width="480" alt="StickS3 game selector showing Blackjack and Confucius Say side by side">

## Play

By default, the selector opens when the Stick starts.

- Press **Grey** to switch games.
- Press **Blue** to play the highlighted game.
- Restart the Stick to return to the selector or open the game chosen in **Settings → Dual boot**.

Choose **Select on boot**, **Start Blackjack**, or **Start Phoenix Link** in either game's settings. The choice applies to the next restart and is shared between the two games. Each game starts a fresh session.

## Install

Use an **M5Stack StickS3 (K150, 8 MB)** and a USB data cable. The first install changes the partition layout. Save a backup of the current device before installing. [Installation guide](INSTALL.md)

## Releases

Each release contains the launcher, both games, and a manifest with the exact build hashes and flash addresses. The two games are maintained in their own repositories. [Blackjack Trainer](https://github.com/xberenguer/blackjack-trainer) · [Phoenix Link: Confucius Say](https://github.com/xberenguer/phoenix-link-confucius-say)

The combined firmware has its own version. When either game publishes a stable release, the [bundle workflow](.github/workflows/rebuild.yml) rebuilds both games from the published source tags. A new bundle is published after the package and flash layout pass verification. The browser flasher then picks up the new release.

## Credits

Asset credits and third-party notices live with each game. [Blackjack assets](https://github.com/xberenguer/blackjack-trainer/blob/main/docs/asset-provenance.md) · [Phoenix Link credits](https://github.com/xberenguer/phoenix-link-confucius-say/blob/main/docs/attribution.md) · [Phoenix Link third-party notices](https://github.com/xberenguer/phoenix-link-confucius-say/blob/main/THIRD_PARTY_NOTICES.md)

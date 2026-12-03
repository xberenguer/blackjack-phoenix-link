#pragma once

#include "blackjack_theme_roll.h"

BlackjackTheme rollBlackjackTheme();
void launchGame(BlackjackTheme theme);
void showPhoenixLoading();
void startPhoenixCoinPreparation();
void finishPhoenixCoinPreparation();
enum class PhoenixBootStage : uint8_t { First, Banks, Game, Audio, Effects, Ready };
void reportPhoenixBootStage(PhoenixBootStage stage);
uint32_t phoenixBootUs(PhoenixBootStage stage);

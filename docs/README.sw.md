# Dino Trading Bot

Bot ya MetaTrader 5 iliyojengwa kutoka doc "Adaptive Institutional Model v2.0".

## Jinsi ya kutumia

Fungua MetaTrader 5 na uingie kwenye akaunti kwanza, kisha bofya mara mbili:

| Faili | Kazi |
|---|---|
| **`FUNGUA_DINO.bat`** | **Dirisha lenye button. Hili ndilo la kutumia kila siku** |
| `1_BACKTEST.bat` | Inapakua data mpya na kufanya backtest |
| `2_SIGNAL.bat` | Inachambua soko na kuandika signals. **Haitumi order yoyote** |
| `3_DEMO.bat` | Inafanya trade yenyewe, **kwenye akaunti ya DEMO tu** |

### Button kwenye dirisha

- **Imezimwa (kijani, hali ya kuanzia):** bot inafanya trades za majaribio kwa bei halisi za soko. Hakuna order mpya inayotumwa MT5.
- **Imewashwa (nyekundu):** signals mpya za mfumo wa H4 (`trend_core`) zinakuwa orders kwenye MT5, kwa akaunti ya DEMO tu.
- **Trade ya jaribio:** button ndogo inayofungua trade moja ya BTC (lot 0.01, yenye stop loss na take profit) ukichagua BUY au SELL. Demo tu, moja kwa wakati, haihesabiki kwenye matokeo ya mifumo.
- Dhahabu ya M15 (`gold_m15`) ni ya majaribio tu, hata button ikiwashwa. Ina akaunti yake ya karatasi.
- Ukizima tena, trades zilizo wazi MT5 zinabaki na stop yake inaendelea kusogezwa. Hakuna trades mpya.
- Kila ukifungua dirisha upya, button inaanza ikiwa imezimwa.
- Trades za majaribio zinahifadhiwa kwenye `logs/paper/` na zinaendelea ukifungua tena.
- Dirisha, `2_SIGNAL.bat` na `3_DEMO.bat` haviwezi kufanya kazi kwa wakati mmoja.

### Akaunti ndogo

Risk ya kawaida ni 0.5%. Kwenye demo na majaribio, ikiwa hiyo haitoshi lot ndogo kabisa, bot inatumia lot ndogo kabisa
mradi risk isizidi `small_account_max_pct` (6%). Akaunti halisi haitumii kanuni hii.
Backtest ya $1,000 kuanzia Januari 2026: trades 23, mwisho $1,324, kushuka kwa juu kabisa 11.8%. Dhahabu haikuingia kabisa kwa sababu stop yake ni pana.

### Ulinzi

- Hatari ya trades zote zilizo wazi kwa pamoja haizidi 8% (`max_total_open_risk_pct`). Kwa $1,000 bila kikomo hiki ilifika 13.7%.
- Trade ya bot ikipoteza stop loss yake, bot inairudisha.
- Internet ikikatika, dirisha linaonyesha kosa badala ya bei za zamani.
- Kompyuta hailali (sleep) wakati button imewashwa au trade ya bot iko wazi MT5. Kufunga kifuniko cha laptop bado kunaweza kuilaza.
- Trade ikifunguka au kufungwa, dirisha linatoa mlio na jina lake linabadilika.

- Kuzuia trades mpya: tengeneza faili tupu linaloitwa `STOP` kwenye folder hili. Trades zilizo wazi zinaendelea kulindwa.
- Kuzima bot: bonyeza `Ctrl+C` kwenye dirisha lake. Stop loss inabaki kwa broker, lakini haitasogezwa mpaka uwashe tena.
- Kumbukumbu: `logs/bot.log` na `logs/decisions.csv`.
- Kompyuta lazima iwe imewashwa na MT5 iwe wazi. Kitufe cha "Algo Trading" kiwe kijani kwa mode ya demo.

Mode ya akaunti halisi (`--mode real`) imefungwa mpaka uandike `"allow_real": true` kwenye `config.json`.

## Mfumo unaotumika: `trend_core`

Masoko: XAUUSDm, BTCUSDm, USTECm (yale doc inayaita VOLATILE).

1. **Trend:** EMA 21 na EMA 50 za D1 zinaamua upande.
2. **Kuingia:** bar ya H4 inafunga nje ya high au low ya bars 55 zilizopita (external liquidity), upande wa trend ya D1.
3. **Stop:** ATR 5 za H4 kutoka bei ya kuingia. Inasogea kufuata bei bora na hairudi nyuma.
4. **Take profit:** hakuna. Faida inaachwa ikue mpaka trailing stop iguswe. Wastani wa kushikilia ni siku 12.
5. **Risk:** 0.5% kwa trade, daily loss 3%, weekly loss 6%, hasara 3 mfululizo = mapumziko ya saa 12, trades 5 kwa wakati mmoja, moja kwa kila symbol.

## Matokeo ya backtest

Gharama zilizohesabiwa: spread iliyorekodiwa, slippage na swap. Stop na target zikiguswa bar moja, inahesabiwa hasara.
Hesabu inachukulia akaunti yenye ukubwa wa kutosha kwa lot yoyote.

| Preset | Kipindi | Trades | Win | PF | Faida | Max DD |
|---|---|---|---|---|---|---|
| **trend_core** | 2021-07 hadi 2025 (maendeleo) | 173 | 41.6% | 1.50 | +14.7% | 3.2% |
| **trend_core** | **2026 (mtihani)** | 38 | 44.7% | **2.11** | **+6.6%** | 1.5% |
| swing_medium (doc) | 2023 hadi 2025 | 1306 | 34.6% | 0.85 | -33.1% | 35.1% |
| swing_medium (doc) | 2026 | 432 | 34.3% | 0.80 | -18.1% | 23.1% |
| profile_strict (doc) | 2026 | 56 | 41.1% | 1.09 | -0.2% | 3.8% |
| no_filters | 2026 | 1045 | 37.6% | 0.97 | -7.8% | 15.6% |
| intraday_m15 (doc) | data yote ya M5 | 2031 | 37.1% | 0.96 | -8.6% | 36.9% |

Data ya 2026 haikutumika kuchagua mipangilio ya `trend_core`. Ilifunguliwa mara moja, baada ya mipangilio kufungwa.

### Kwa nini mfumo wa doc haukutumika kama ulivyo

Vichujio 12 na aina 5 za exit vilijaribiwa kwenye H1 na H4 (michanganyiko 120). Hakuna uliokuwa na faida ya maana katika vipindi vyote.
Ripoti ya Feb 26 hadi Mar 26 ilikuwa na trades 5 hadi 15 kwa symbol. Kwa kipindi hicho hicho swing_medium inatoa PF 1.45 hapa pia,
lakini mwaka mzima inapoteza.

## Utafiti wa trades nyingi kwa siku (28 Des 2026)

Swali: je, bot inaweza kufanya trades ~10 kwa siku zenye faida? Jibu la data hii: **hapana**.

| Kilichopimwa | Kipindi | Trades | Matokeo |
|---|---|---|---|
| Mifumo 18 ya haraka ya M15 na control moja, masoko 7 (breakout, fade, pullback, RSI, London/New York range) | 2022-10 hadi 2025 | ~147,000 | Hakuna yenye faida ya maana. PF 0.80 hadi 1.01 |
| `trend_core` kwenye masoko mengine 26 (forex, indices, mafuta, fedha, ETH) | 2021-07 hadi 2025 | 1,372 | PF 0.71, wastani -0.13R |
| Trend ya H1 (120/5), dhahabu, fedha, BTC, ETH, NASDAQ | mtihani 2026 | 157 | PF 1.19. Haikufikia kigezo cha 1.2 |
| `gold_m15`, injini kamili ya bot | 2022-10 hadi 2025 | 416 | PF 1.27 |
| `gold_m15`, injini kamili ya bot | mtihani 2026 | 133 | PF 1.12. Haikufikia kigezo; trades za kinyume zilipata sawa |
| `gold_m15` kwa akaunti ya $1,000 | 2026 | 124 | -$70, kushuka hadi 36% |

- Trade ndogo inalipa spread ile ile kama trade kubwa. Ndiyo maana mifumo ya haraka inapoteza.
- `trend_core` kutofanya kazi kwenye masoko mengine ni **onyo**: huenda sehemu ya matokeo yake mazuri ilitokana na dhahabu, BTC na NASDAQ kuwa na trends kubwa miaka hii. Ijaribu kwenye demo kwanza.
- 2026 sasa imeshaangaliwa mara kadhaa. Kipimo cha kweli kinachofuata ni trades mpya za majaribio.

### Maboresho yaliyojaribiwa kwenye `trend_core` na kukataliwa

- Stop fupi (ATR 3 au 4): 2021-2023 faida ilikaribia sifuri.
- Vichujio vya D1 structure, displacement, ADX, D1 close: havikuboresha nusu zote mbili za 2021-2025.
- "Not overextended": iliboresha 2021-2025, lakini 2026 ilishusha PF kutoka 2.10 hadi 1.21.

## Mambo ya kujua

- **Hii si ahadi ya faida.** 2026 ina trades 38 tu, na makadirio ya wastani wake bado yanagusa sifuri.
- Faida inategemea trades chache kubwa. Ukiondoa 5 bora kati ya 211, PF inashuka kutoka 1.60 hadi 1.25.
- Karibu faida yote ya 2021-2025 ilitoka kwenye BUY, na miaka hiyo dhahabu, BTC na NASDAQ zilipanda sana.
- Kuingia bila mpangilio kwa kufuata trend ile ile na exit ile ile kulitoa +0.13R, breakout +0.16R. Nguvu kubwa iko kwenye trend na trailing stop.
- 2021 ilikuwa hasara ndogo na 2023 karibu sifuri. Hasara 7 mfululizo zilitokea. Tegemea trades ~38 kwa mwaka.
- Bot haijui habari za uchumi (news), kwa sababu doc haina kanuni hiyo.
- **Ukubwa wa akaunti:** stop ni pana, hivyo lot ndogo kabisa inahitaji akaunti kubwa. Kwa risk ya 0.5% (28 Des 2026):
  USTECm ~$10,000, BTCUSDm ~$8,500, XAUUSDm ~$27,500. Kwa akaunti ndogo soma "Akaunti ndogo" juu.

## Tafsiri za doc

Doc haikusema kila kitu. Haya ndiyo yaliyochaguliwa kwa presets za doc:

- R:R ya chini 1.6 inapimwa kwenye TP2, au TP3 pale TP2 yenyewe iko chini ya 1.6 (RANGING).
- CHOPPY inakaguliwa kabla ya RANGING, la sivyo isingefikiwa kamwe. Hali ambayo doc haikuitaja inahesabiwa CHOPPY.
- Hakuna target kabisa = WAIT. Target ya tier 3 pekee = -15%.
- Base threshold ya confidence ni 60, na confidence ya chini ya kuingia ni 55.
- "Swing-Medium" ni H1 na H4/D1 juu yake, micro entry kwenye M15.

## Faili

`dino/features.py` indicators na liquidity, `dino/engine.py` maamuzi, `dino/risk.py` vizuizi vya risk, `dino/backtest.py` backtest,
`dino/live.py` kazi ya live, `dino/paper.py` trades za majaribio, `panel.pyw` dirisha, `config.json` mipangilio, `tests/` majaribio (`python tests/test_dino.py`, `python tests/test_live.py`, `python tests/test_panel.py`).

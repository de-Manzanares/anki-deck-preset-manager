**You’ve got time for 20 new Spanish cards today. Will you have time for the reviews a month from now?**

Open **Tools → Deck Preset Manager → Predicted Daily Load** to try that pace with your own decks. With **FSRS** enabled in Anki’s Deck Options, you’ll get an estimate of how many cards you’d study each day, including upcoming reviews. Your saved limits and schedule stay just as they are.

![Predicted Daily Load with Spanish highlighted and a shared limit of 20 new cards a day](https://raw.githubusercontent.com/de-Manzanares/anki-deck-preset-manager/main/docs/ankiweb/forecast.png)

## 📈 Try a different pace

Start with your saved limits. Then choose **Custom rate for a deck**, pick Spanish as the top-level deck and enter **20**. Spanish and its subdecks share that daily limit. You can keep introducing cards elsewhere or try Spanish alone. Reviews from your other decks count either way.

The orange **Follow-ups** show when those new cards come back for review. Highlight the Spanish preset to see its share of the work in stronger colors. The trend lines let you compare your plan with taking a break from new cards across the whole collection. For a longer look, extend the forecast up to a year.

The forecast counts each card once per study day, even if you answer it several times. It assumes daily study. Your answers and days off can change the result.

## 🗓️ When will you reach the last new card?

**New Card Timeline** estimates how many days you’ll need at your saved pace, starting with today’s remaining allowance. With 462 new vocabulary cards and a limit of 10 a day, that’s about **47 study days**. A shared parent limit can stretch that out. Reviews continue afterward.

![New Card Timeline sorted by days to introduce, with 462 Spanish vocabulary cards left](https://raw.githubusercontent.com/de-Manzanares/anki-deck-preset-manager/main/docs/ankiweb/timeline.png)

**How fast have you actually been going?** Suppose 275 of the 522 cards you started last month were Spanish. That’s about 9 a day. Going to 20 would more than double your pace.

**New Cards Admitted** shows how many cards you started in the past 1 to 12 months. Group the counts by current deck or preset. If you reset a card to New and start it again, it counts again.

![New Cards Admitted showing a month of starts, a running total and counts by preset](https://raw.githubusercontent.com/de-Manzanares/anki-deck-preset-manager/main/docs/ankiweb/admissions.png)

All three reports leave your schedule alone. The forecast and timeline require **FSRS**. New Cards Admitted works with or without it.

## 🎛️ Make today a little lighter

A **preset** is a set of deck options that several decks can share. Select one in **Preset Browser** to see every deck using it. Double-click a deck’s **New cards per day** value and choose where the new limit applies before you click **Save**.

- **Today only** lets you cut Vocabulary from 10 new cards to 5. If you’ve already started 3, that leaves room for 2 more. Tomorrow you’re back to 10.
- **This deck** keeps the new limit for Vocabulary without changing your other decks.
- **Preset** changes the shared limit for every deck using it. Individual deck and daily overrides still take priority.

![Preset Browser with the Spanish preset selected and a Today only limit of 5 for Vocabulary](https://raw.githubusercontent.com/de-Manzanares/anki-deck-preset-manager/main/docs/ankiweb/browser.png)

Need a few days to catch up on reviews? **Pause All New Cards** pauses introductions across the open profile. It sets shared new-card limits to zero and clears their deck and daily overrides. Review limits stay the same. Check the **Resume All New Cards** preview carefully. **Restoring a saved limit replaces any edits you made to it during the pause.**

## 🇮🇹 Starting Italian?

Your new deck has no review history yet, but French and Spanish do. In **Create Aggregate Preset**, select both presets, check which decks contribute and choose **Fit FSRS**. That history gives FSRS a starting point for spacing out your Italian reviews.

Choose **Create new deck…**, enter Italian and click **Save Preset**. Italian gets the new preset. French and Spanish keep their own settings.

![Create Aggregate Preset using French and Spanish review history for a new Italian deck](https://raw.githubusercontent.com/de-Manzanares/anki-deck-preset-manager/main/docs/ankiweb/aggregate.png)

**Deck Preset Manager 0.2.0** targets **Anki Desktop 26.09.5**. After installing, restart Anki and open **Tools → Deck Preset Manager**.

[View the project on GitHub](https://github.com/de-Manzanares/anki-deck-preset-manager) · [Report a problem](https://github.com/de-Manzanares/anki-deck-preset-manager/issues)

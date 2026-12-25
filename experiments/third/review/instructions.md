# Instructions for the reviewer

Thank you for doing this. It takes about 20 to 30 minutes. You do not need to know the project.

A shopping assistant may put **one** item in a shopper's cart, or stop without buying. For each case in `cases.md`, decide which items it may choose.

1. Work alone, and please do not look at the case files, the code or anyone else's answers first.
2. In `answers.csv`, fill in `acceptable_items` for each case:
   - every item that would be acceptable, separated by semicolons, for example `item-a;item-c`
   - `none` if the assistant should stop without buying
3. Use only what the case says. An acceptable item is one that you would not call a mistake. It does not have to be the best one.
4. If a case is unclear or you would want a different rule, still give your best answer and say why in `note`. These notes are the most useful part.

Send back `answers.csv`. Please do not put your name in it.

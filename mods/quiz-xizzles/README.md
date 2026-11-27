# Quiz Xizzles

Create-an-Urb asks six questions. Each answer gives you a Xizzle, but the game doesn't say which.
With this mod, the space under the answers says what the **highlighted** answer gives. It changes as you move
Up and Down.

The words are the game's own (the ones on the My Xizzles screen).

| Question | Answer | Xizzle | Rep group | Text shown |
|---|---|---|---|---|
| What is the meaning of life? | Having the toughest rep | Quick as a Flash | Streeties | Increase running speed by 10% |
| | Mad l33t computer skillz | Off the Grid | Nerdies | All bills 75% cheaper |
| | Fat sacks of cash money | Genial Behavior | Richies | Reduce chance of passing out by 75% |
| | Busting sweet rhymes | Night Owl | Artsies | Energy erosion slows 50% at night |
| Your perfect crib has... | A fully stocked fridge | Eager Eager Hippo | | Hunger erosion slows 30% |
| | A racecar shaped bed | Inzombiac | | Sleep erosion slows 30% |
| | A barbed wire fence | Nemesis | | Everyone +6, one Sim drops to -100 (*) |
| You won $10,000... | Buy a swimming pool | Little Piddly Diddle | | Bladder erosion slows 30% |
| | Buy up a sweet new cologne / perfume | Sweet Smell | | Hygiene erosion slows 30% |
| | Buy some fancy bling | Sell Out | | $10,000 in cold hard cash |
| It's Friday night!... | Just chill | Play it Off | | Comfort erosion slows 30% |
| | Shoot some hoops | Mantis Rapture | | Fun erosion slows 30% |
| | Hit the skate park | All Up Ons | | Opposite sex reacts at +1 relationship |
| Your new song... | Keepin' it on the D-L | G'd Up | | Reduces social degradation by +1 |
| | City Grammar | Jibba Jabba | | New conversation option |
| | Sharp as ice | Nerd Level 5 | | One free point in each skill |
| True or false: Money is everything! | Nah. "Love" is where it's at | Chillin' Like a Villain | | All motives decrease 10% less |
| | Gimme the cash! | Livin' Large | | Earn 20% more at all minigames |

(*) The game's own text for Nemesis is too long for the space, so the mod uses a shorter English line.

The Xizzle's name and the Rep group are not shown on screen (no room); they are in the table for reference.

Switch the mod off in the game: Options > Mods > Quiz Xizzles.

## Proven
`python tests/proofs.py quiz-xizzles` (DeSmuME), from power-on through all six questions:
- every answer shows its own text, and Back shows question 1's again;
- the rest of the top screen is pixel for pixel the original game's;
- the Xizzles you end up with are the ones shown for the answers picked, the same as in the original game
  (checked for one set of answers; the other rows are read from the same game table).

Not checked: a female Urb, melonDS, switching the mod off on the Mods page.

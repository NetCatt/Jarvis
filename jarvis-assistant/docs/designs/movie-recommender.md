# Movie and series picks from Stremio

"Mike, what should I watch tonight?" returns three unseen titles that fit Fas's taste, each with a true reason. Plain code does all of it. No language model is involved.

## Data
- **History.** Read from the Stremio app's local storage. No login key is used. A copy is kept in Mike's database.
- **Details.** Stremio's public catalog, Cinemeta: genres, director, cast, writer, year, runtime, rating and plot. Saved locally and refreshed weekly, so picks work offline.

## Ranking
1. **Points per title.** Finished 1, series with three or more watches 1.5, "loved" 2, "hated" -2, stopped partway 0. Points for finished titles fade with a one-year half-life, never below half.
2. **Candidates.** Popular titles in the five best genres, plus titles by the ten best people with their credits checked.
3. **Left out.** Seen or started, suggested in the last 60 days, rated under 6, films under an hour, films about a person in them, and documentaries unless asked for.
4. **Score.** Each signal is put on one scale, then weighted.

| Signal | Movies | Series |
|---|---|---|
| Shared actors, directors, writers | 3 | 3 |
| Genre | 1 | 1 |
| Plot similarity | 1 | 1 |
| Rating | 0 | 2 |
| Mood, when given | 4 | 4 |
| Likeness to a named title | 8 | 8 |

5. **Three picks.** The best match, the next best that is not too similar, and a wild card rated 7 or more with none of the usual people.
6. **Learning.** Opening, finishing, loving or hating a pick moves each weight by up to 10%, never beyond half or double its start.

## Test
`python scripts/test_movie_ranking.py` hides each finished title and ranks it against 200 others. Sequels are hidden too. Chance is 10% in the top 20.

| Top 20 | Movies | Series |
|---|---|---|
| Rating only | 10% | 14% |
| People only | 42% | 11% |
| Weights used | 41% | 24% |

- For movies the mix ties with people alone in the top 20 and beats it in the top 50, 71% to 62%.
- Movies and series learn separately. Mixing them made both worse.
- Series picks are weak. The sample is small and the test only shows they beat rating.
- The mood and likeness weights were set by looking at results, not by this test.

## Tried and removed
Titles suggested by a cloud model from a description of the taste. After checking against the catalog, 13 new titles were added and none reached any of 18 picks.

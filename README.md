# Cards

[Visit cardslearning.app](https://cardslearning.app/) · [Search the public library](https://cardslearning.app/search)

Cards is a study app for creating flashcards, practicing with quizzes, and preparing for exams. Browse public decks, quizzes, and collections without an account, or sign in to save your progress.

- **Create** decks with multiple accepted answers, build custom quizzes, and import or export CSV and text files.
- **Practice** with flashcards, matching, reordering, and spaced repetition.
- **Prepare for exams** with daily targets, weak-card review, and timed mock quizzes.
- **Track progress** with study statistics and quiz history.
- **Share** public or unlisted materials and invite others to edit decks and quizzes.

## Run locally

Cards uses Python 3.13 and Flask. Local development defaults to SQLite.

From the repository root in PowerShell, run these commands.

```powershell
# Create and activate a virtual environment
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install dependencies, apply migrations, and start Cards
python -m pip install --require-hashes -r requirements-dev.txt
python -m flask db upgrade
python -m flask --app app:start_web run
```

Open [localhost:5000](http://localhost:5000/). On startup, Cards publishes new [sample decks, quizzes, and collections](samples/README.md) to the local database.

## Project resources

[Development](docs/DEVELOPMENT.md) · [API](docs/API.md) · [Deployment](docs/DEPLOYMENT.md) · [Security](docs/SECURITY.md) · [License (AGPL-3.0)](LICENSE)

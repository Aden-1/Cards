"""Public discovery pages, metadata and crawler directives for Cards."""

from xml.etree import ElementTree as XML

from flask import Response, abort, current_app, g, render_template, request, session, url_for
from jinja2 import pass_context
from sqlalchemy import func

from .database import public_rows
from .extensions import db
from .models import (
    Card,
    CollectionRating,
    CuratedCollection,
    CuratedCollectionDeck,
    Deck,
    DeckRating,
    Quiz,
    QuizQuestion,
    QuizRating,
    User,
)


# Use the same visibility rules for the library and sitemap. A session never
# expands the set of content we advertise to a crawler.
LIBRARY = {
    'decks': (Deck, Deck.deck_id, Deck.description, Deck.detailed_description,
              'Flashcard decks', 'public_deck_detail', 'deck_slug'),
    'quizzes': (Quiz, Quiz.quiz_id, Quiz.title, Quiz.description,
                'Practice quizzes', 'public_quiz_detail', 'quiz_slug'),
    'collections': (CuratedCollection, CuratedCollection.collection_id, CuratedCollection.title,
                    CuratedCollection.description, 'Deck collections', 'public_collection', 'collection_slug'),
}
PAGE_SIZE = 10
SITEMAP_SIZE = 10000

# Use the same list for search previews and sitemap links. These endpoints
# also serve personalized forms and activities, so only list their base URLs.
LANDING_PAGES = {
    'guides': (
        'How to import flashcards and create collections | Cards',
        'Move decks from Quizlet, Knowt, Anki, Brainscape or RemNote into Cards and organize them into collections.',
    ),
    'search': ('Search Flashcards and Quizzes | Cards',
               'Search public flashcard decks and practice quizzes by subject, class, keyword or tag.'),
    'view': ('Study Flashcards | Cards',
             'Choose a flashcard deck, reveal answers at your own pace and review questions with keyboard shortcuts.'),
    'match': ('Flashcard Matching Game | Cards',
              'Play a matching game with a flashcard deck. Match each question to its answers and practice tricky pairs.'),
    'reorder': ('Flashcard Ordering Game | Cards',
                'Practice sequences by putting shuffled flashcards back in order. Try a timeline or the steps of a process.'),
    'quiz': ('Take a Practice Quiz | Cards',
             'Take a public quiz or turn a flashcard deck into a scored practice test. Choose the question count and timer.'),
    'login': ('Log In to Cards', 'Log in to Cards to access your decks, saved quizzes and study progress.'),
    'register': ('Create a Cards Account',
                 'Create a Cards account to build flashcard decks, save quizzes and track your progress.'),
}


def _landing_available(endpoint):
    return endpoint != 'register' or current_app.config['PUBLIC_REGISTRATION_ENABLED']


def _public_rows(section, previews=False):
    model, key, title, description, *_ = LIBRARY[section]
    columns = [key.label('id'), model.slug, title.label('title'), description.label('summary')]
    if previews:
        columns.append(model.tags.label('tags'))
        if model is Deck:
            size = db.select(func.count(Card.card_id)).where(
                Card.deck_id == Deck.deck_id,
            ).correlate(Deck).scalar_subquery()
            rating_model, rating_key = DeckRating, 'deck_id'
            columns.append(Deck.sortable.label('sortable'))
        elif model is Quiz:
            size = db.select(func.count(QuizQuestion.question_id)).where(
                QuizQuestion.quiz_id == Quiz.quiz_id,
            ).correlate(Quiz).scalar_subquery()
            rating_model, rating_key = QuizRating, 'quiz_id'
            columns.append(db.cast(db.null(), db.Boolean).label('sortable'))
        else:
            size = db.select(func.count()).select_from(CuratedCollectionDeck).join(
                Deck, Deck.deck_id == CuratedCollectionDeck.deck_id,
            ).join(User, User.user_id == Deck.owned_by).where(
                CuratedCollectionDeck.collection_id == CuratedCollection.collection_id,
                Deck.is_public.is_(True), Deck.is_suspended.is_(False), User.is_active.is_(True),
            ).correlate(CuratedCollection).scalar_subquery()
            rating_model, rating_key = CollectionRating, 'collection_id'
            columns.append(db.cast(db.null(), db.Boolean).label('sortable'))
        rating_count = db.select(func.count()).select_from(rating_model).where(
            getattr(rating_model, rating_key) == key,
        ).correlate(model).scalar_subquery()
        average_rating = db.select(func.avg(rating_model.rating)).where(
            getattr(rating_model, rating_key) == key,
        ).correlate(model).scalar_subquery()
        columns.extend([
            size.label('size'),
            rating_count.label('rating_count'),
            average_rating.label('average_rating'),
        ])
    rows = db.session.query(*columns).join(
        User, model.owned_by == User.user_id,
    ).filter(User.is_active, model.is_public)
    if model is not CuratedCollection:
        rows = rows.filter(model.is_suspended.is_(False))
    return rows


def _detail_path(section, slug):
    *_, endpoint, parameter = LIBRARY[section]
    return url_for(endpoint, **{parameter: slug})


def _absolute(path):
    # Never build canonical or social links from a visitor's Host header.
    return current_app.config['SITE_ORIGIN'].rstrip('/') + path


def library(section):
    if section not in LIBRARY:
        abort(404)
    page = request.args.get('page', '1')
    if not page.isascii() or not page.isdigit() or len(page) > 7 or int(page) < 1:
        abort(404)
    page = int(page)
    key = LIBRARY[section][1]
    # Library entries are already limited to public, active creators.
    query = _public_rows(section, previews=True).order_by(
        key.desc(),
    ).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE + 1)
    rows = public_rows(query.statement)
    if page > 1 and not rows:
        abort(404)
    has_next = len(rows) > PAGE_SIZE
    pagination = {
        'page': page, 'per_page': PAGE_SIZE, 'has_prev': page > 1,
        'has_next': has_next,
        'prev_page': page - 1 if page > 1 else None,
        'next_page': page + 1 if has_next else None,
    }
    entries = [
        (
            {
                'id': row.id,
                'slug': row.slug,
                'title': row.title,
                'summary': row.summary,
                'tags': row.tags or '',
                'sortable': bool(row.sortable),
                'size': int(row.size or 0),
                'rating_count': int(row.rating_count or 0),
                'average_rating': round(float(row.average_rating or 0), 1),
            },
            _detail_path(section, row.slug),
        )
        for row in rows[:PAGE_SIZE]
    ]
    return render_template(
        'library.html', section=section, heading=LIBRARY[section][4], page=page,
        entries=entries, has_next=has_next, pagination=pagination,
    )


@pass_context
def search_metadata(context):
    """Opt in known public pages only. Do not include user state or private tokens."""
    endpoint = request.endpoint
    if 'share_token' in request.args or 'quiz_share_token' in request.args:
        return None
    path = request.path
    schema = 'WebPage'
    details = {}
    if request.method not in ('GET', 'HEAD'):
        return None
    if endpoint == 'index':
        title = 'Cards | Flashcards, Practice Quizzes & Study Games'
        description = ('Create and study flashcards, take practice quizzes and play matching games. '
                       'Find public decks by topic and use spaced repetition to review what you learn.')
        schema = 'WebSite'
    elif endpoint in LANDING_PAGES:
        # Keep searches, per-deck routes, login destinations and age-check steps private.
        if request.args or request.view_args or not _landing_available(endpoint):
            return None
        if endpoint == 'register' and session.get('signup_age_group'):
            return None
        title, description = LANDING_PAGES[endpoint]
    elif endpoint == 'library' and context.get('entries'):
        title = context['heading']
        description = f"Browse public {title.lower()} on Cards. Choose a topic and start studying."
        if context['page'] > 1:
            title += f" – Page {context['page']}"
            path += f"?page={context['page']}"
        title += ' | Cards'
        schema = 'CollectionPage'
    elif endpoint == 'public_deck_detail' and context.get('deck'):
        deck = context['deck']
        if not deck.is_public or deck.is_suspended or not deck.owner.is_active:
            return None
        name = deck.description or 'Untitled'
        title = f'{name} Flashcards | Cards'
        # Include the topics displayed on the deck, even when its creator skipped the summary.
        topics = [tag.strip() for tag in (deck.tags or '').split(',') if tag.strip()]
        details['learningResourceType'] = 'Flashcards'
        description = deck.detailed_description or f'Study {name} with {len(deck.cards)} flashcards.'
        if topics:
            details['keywords'] = topics
            if not deck.detailed_description:
                description += f" Review {', '.join(topics)}."
        schema = 'LearningResource'
    elif endpoint == 'public_quiz_detail' and context.get('quiz'):
        quiz = context['quiz']
        if not quiz.is_public or quiz.is_suspended or not quiz.owner.is_active:
            return None
        title = f'{quiz.title} | Practice Quiz on Cards'
        description = quiz.description or f'Test your knowledge of {quiz.title} with this {len(quiz.questions)}-question practice quiz on Cards.'
        schema = 'LearningResource'
    elif endpoint == 'public_collection' and context.get('collection'):
        collection = context['collection']
        if not collection.is_public or not collection.owner.is_active:
            return None
        title = f'{collection.title} | Flashcard Collection on Cards'
        description = collection.description or f'Explore the {collection.title} collection and study its flashcard decks in order.'
        schema = 'CollectionPage'
    elif endpoint == 'creator_profile' and context.get('creator'):
        if request.args or not (context['decks'] or context['quizzes'] or context['collections']):
            return None
        username = context['creator'].username
        path = url_for(endpoint, username=username)
        title = f'{username} | Study Materials on Cards'
        description = f'Explore public flashcards, practice quizzes and collections created by {username} on Cards.'
        schema = 'CollectionPage'
    elif endpoint and endpoint.startswith('policy_') and context.get('policies'):
        label = context['policies'][context['page']]
        title = f'{label} | Cards'
        description = f'Read the Cards {label} page and find out how to contact the Cards team.'
    else:
        return None

    # Keep preview copy concise and render JSON with Jinja's safe JSON encoder.
    description = ' '.join(description.split())
    if len(description) > 165:
        description = description[:162].rsplit(' ', 1)[0] + '…'
    g.public_search_page = True
    return {
        '@context': 'https://schema.org', '@type': schema, 'url': _absolute(path),
        'name': 'Cards' if schema == 'WebSite' else title, 'headline': title,
        'description': description, 'inLanguage': 'en',
        'image': _absolute(url_for('static', filename='cards-preview.png')),
        **details,
    }


def robots():
    # Allow crawlers to read noindex directives even on non-public pages.
    return Response('User-agent: *\nAllow: /\nSitemap: ' + _absolute('/sitemap.xml') + '\n',
                    mimetype='text/plain')


def _xml(paths, index=False):
    root = XML.Element('sitemapindex' if index else 'urlset',
                       xmlns='http://www.sitemaps.org/schemas/sitemap/0.9')
    for path in paths:
        item = XML.SubElement(root, 'sitemap' if index else 'url')
        XML.SubElement(item, 'loc').text = _absolute(path)
    return Response(XML.tostring(root, encoding='utf-8', xml_declaration=True),
                    mimetype='application/xml', headers={'Cache-Control': 'no-cache'})


def sitemap():
    # Split large sites into bounded files. Keep a single file for smaller sites.
    counts = {section: _public_rows(section).count() for section in LIBRARY}
    pages = _site_paths(counts)
    if sum(counts.values()) + len(pages) <= SITEMAP_SIZE:
        return _xml(pages + [
            path for section in LIBRARY for path in _content_paths(section, 1)
        ])
    files = ['/sitemap-pages-1.xml']
    for section, count in counts.items():
        files.extend(f'/sitemap-{section}-{i + 1}.xml' for i in range((count + SITEMAP_SIZE - 1) // SITEMAP_SIZE))
    return _xml(files, index=True)


def _site_paths(counts):
    paths = ['/', '/privacy', '/terms', '/cookies', '/acceptable-use', '/contact']
    paths.extend(url_for(endpoint) for endpoint in LANDING_PAGES if _landing_available(endpoint))
    paths.extend(url_for('library', section=section) for section, count in counts.items() if count)
    return paths


def _content_paths(section, page):
    model, key, *_ = LIBRARY[section]
    rows = _public_rows(section).with_entities(model.slug).order_by(key)
    rows = rows.offset((page - 1) * SITEMAP_SIZE).limit(SITEMAP_SIZE)
    return [_detail_path(section, row.slug) for row in rows]


def sitemap_part(section, page):
    if section == 'pages' and page == 1:
        return _xml(_site_paths({name: _public_rows(name).first() for name in LIBRARY}))
    if section not in LIBRARY or not 1 <= page <= 50000:
        abort(404)
    paths = _content_paths(section, page)
    if not paths:
        abort(404)
    return _xml(paths)


def register_discovery(app):
    app.jinja_env.globals['search_metadata'] = search_metadata
    app.add_url_rule('/library/<section>', view_func=library)
    app.add_url_rule('/robots.txt', view_func=robots)
    app.add_url_rule('/sitemap.xml', view_func=sitemap)
    app.add_url_rule('/sitemap-<section>-<int:page>.xml', view_func=sitemap_part)

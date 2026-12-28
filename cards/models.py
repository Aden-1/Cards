from sqlalchemy import CheckConstraint, event, func
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db
from .identity import canonical_email, canonical_username, display_username, recovery_email_digest
from .search_index import register_metadata_hooks
from .urls import reserve_slug


# Account and ownership models.
class User(db.Model):
    user_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    username = db.Column(db.String(100), nullable=False, unique=True)
    canonical_username = db.Column(db.String(40), nullable=False, unique=True)
    email = db.Column(db.String(255), nullable=True, unique=True)
    canonical_email = db.Column(db.String(255), nullable=True, unique=True)
    # Keyed digest used by the password-reset worker; it is not reversible and
    # keeps the raw recovery address out of queue payloads.
    recovery_email_digest = db.Column(db.String(64), nullable=True, unique=True, index=True)
    email_verified_at = db.Column(db.DateTime, nullable=True)
    email_verification_version = db.Column(db.Integer, nullable=False, default=0, server_default=db.text('0'))
    password_hash = db.Column(db.String(255), nullable=False)
    auth_version = db.Column(db.Integer, nullable=False, default=0, server_default=db.text('0'))
    two_factor_method = db.Column(db.String(10), nullable=False, default='none', server_default=db.text("'none'"))
    two_factor_totp_secret = db.Column(db.Text, nullable=True)
    # Remember the last accepted 30-second window, never the code itself.
    two_factor_totp_last_step = db.Column(db.BigInteger, nullable=True)
    two_factor_totp_pending_secret = db.Column(db.Text, nullable=True)
    two_factor_email_code_hash = db.Column(db.String(255), nullable=True)
    two_factor_email_code_expires_at = db.Column(db.DateTime, nullable=True)
    two_factor_recovery_code_hashes = db.Column(db.Text, nullable=True)
    role = db.Column(db.String(20), nullable=False, default='standard', server_default=db.text("'standard'"))
    theme_preference = db.Column(db.String(10), nullable=False, default='dark', server_default=db.text("'dark'"))
    mastery_strategy_preference = db.Column(db.String(30), nullable=False, default='spaced', server_default=db.text("'spaced'"))
    match_strategy_preference = db.Column(db.String(30), nullable=False, default='standard_shuffle', server_default=db.text("'standard_shuffle'"))
    study_reminder_enabled = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text('false'))
    study_reminder_minutes = db.Column(db.Integer, nullable=False, default=1080, server_default=db.text('1080'))
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.text('true'))
    created_at = db.Column(db.DateTime, nullable=False, server_default=func.now())
    updated_at = db.Column(db.DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
    decks_owned = db.relationship('Deck', backref='owner', lazy=True, cascade='all, delete-orphan', passive_deletes=True)
    quizzes_owned = db.relationship('Quiz', backref='owner', lazy=True, cascade='all, delete-orphan', passive_deletes=True)
    mastery_progress = db.relationship('CardMasteryProgress', backref='user', lazy=True, cascade='all, delete-orphan', passive_deletes=True)
    match_progress = db.relationship('MatchPairProgress', backref='user', lazy=True, cascade='all, delete-orphan', passive_deletes=True)
    quiz_attempts = db.relationship('QuizAttempt', backref='user', lazy=True, passive_deletes=True)
    quiz_results = db.relationship('QuizResult', backref='user', lazy=True, cascade='all, delete-orphan', passive_deletes=True)

    __table_args__ = (
        CheckConstraint("role IN ('standard', 'moderator', 'admin')", name='ck_user_role'),
        CheckConstraint("theme_preference IN ('light', 'dark')", name='ck_user_theme_preference'),
        CheckConstraint("mastery_strategy_preference IN ('linear', 'weakest_first', 'spaced', 'mastery_mix', 'random')", name='ck_user_mastery_strategy'),
        CheckConstraint("match_strategy_preference IN ('standard_shuffle', 'retry_misses', 'progressive_build', 'reverse_pressure', 'timed_recovery', 'weakest_first', 'mastery_mix')", name='ck_user_match_strategy'),
        CheckConstraint('study_reminder_enabled IS TRUE OR study_reminder_enabled IS FALSE', name='ck_user_study_reminder_enabled_boolean'),
        CheckConstraint('study_reminder_minutes BETWEEN 0 AND 1439', name='ck_user_study_reminder_minutes_range'),
        CheckConstraint('auth_version >= 0', name='ck_user_auth_version_nonnegative'),
        CheckConstraint('email_verification_version >= 0', name='ck_user_email_verification_version_nonnegative'),
        CheckConstraint("two_factor_method IN ('none', 'email', 'totp')", name='ck_user_two_factor_method'),
        CheckConstraint('is_active IS TRUE OR is_active IS FALSE', name='ck_user_is_active_boolean'),
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self):
        return self.is_active and self.role == 'admin'


class Feedback(db.Model):
    """Keep messages separate from accounts, email delivery and audit logs."""
    feedback_id = db.Column(db.Integer, primary_key=True)
    message = db.Column(db.Text, nullable=False)
    page = db.Column(db.String(100))
    # An uncategorized message stays in the inbox until an admin saves it.
    category = db.Column(db.String(16))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())


class AuditLog(db.Model):
    """Append-only operational audit records retained independently of accounts."""
    log_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    occurred_at = db.Column(db.DateTime, nullable=False, server_default=func.now(), index=True)
    actor_id = db.Column(db.Integer, nullable=True, index=True)
    event = db.Column(db.String(80), nullable=False, index=True)
    outcome = db.Column(db.String(20), nullable=False, index=True)
    target_type = db.Column(db.String(40), nullable=True, index=True)
    target_id = db.Column(db.String(80), nullable=True, index=True)
    ip_address = db.Column(db.String(64), nullable=True)
    metadata_json = db.Column(db.Text, nullable=True)

    __table_args__ = (
        CheckConstraint("outcome IN ('success', 'failure', 'info')", name='ck_audit_log_outcome'),
        db.Index('ix_audit_log_event_occurred_at', 'event', 'occurred_at'),
    )


# Flashcard models.
class Deck(db.Model):
    slug = db.Column(db.String(110), nullable=False, unique=True)
    deck_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    owned_by = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), nullable=False, index=True)
    description = db.Column(db.String(255), nullable=True)
    detailed_description = db.Column(db.Text, nullable=True)
    tags = db.Column(db.String(255), nullable=True)
    sortable = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text('false'))
    is_public = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text('false'), index=True)
    is_featured = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text('false'), index=True)
    is_suspended = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text('false'))
    cards = db.relationship('Card', backref='deck', lazy=True, cascade='all, delete-orphan', passive_deletes=True)
    tag_rows = db.relationship('DeckTag', backref='deck', lazy=True, cascade='all, delete-orphan', passive_deletes=True)
    collaborators = db.relationship('DeckCollaborator', backref='deck', lazy=True, cascade='all, delete-orphan', passive_deletes=True)
    share_links = db.relationship('DeckShareLink', backref='deck', lazy=True, cascade='all, delete-orphan', passive_deletes=True)

    __table_args__ = (
        db.Index('ix_deck_public_featured_id', 'is_public', 'is_featured', 'deck_id'),
        CheckConstraint('sortable IS TRUE OR sortable IS FALSE', name='ck_deck_sortable_boolean'),
        CheckConstraint('is_public IS TRUE OR is_public IS FALSE', name='ck_deck_is_public_boolean'),
        CheckConstraint('is_featured IS TRUE OR is_featured IS FALSE', name='ck_deck_is_featured_boolean'),
        CheckConstraint('is_suspended IS TRUE OR is_suspended IS FALSE', name='ck_deck_is_suspended_boolean'),
    )


class DeckTag(db.Model):
    """One normalized tag per deck, used for public tag aggregation."""
    deck_id = db.Column(db.Integer, db.ForeignKey('deck.deck_id', ondelete='CASCADE'), primary_key=True)
    tag_normalized = db.Column(db.String(255), primary_key=True)
    tag_display = db.Column(db.String(255), nullable=False)

    __table_args__ = (
        db.Index('ix_deck_tag_normalized_deck_id', 'tag_normalized', 'deck_id'),
    )


class DeckCollaborator(db.Model):
    """An account that may edit a deck without becoming its owner."""
    deck_id = db.Column(db.Integer, db.ForeignKey('deck.deck_id', ondelete='CASCADE'), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=func.now())
    user = db.relationship('User')


class DeckShareLink(db.Model):
    """Opaque unlisted URL granting read-only access, optionally with copying."""
    token = db.Column(db.String(64), primary_key=True)
    deck_id = db.Column(db.Integer, db.ForeignKey('deck.deck_id', ondelete='CASCADE'), nullable=False, index=True)
    permission = db.Column(db.String(10), nullable=False, default='view', server_default=db.text("'view'"))
    created_at = db.Column(db.DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint("permission IN ('view', 'copy')", name='ck_deck_share_link_permission'),
    )


class DeckFavorite(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), primary_key=True)
    deck_id = db.Column(db.Integer, db.ForeignKey('deck.deck_id', ondelete='CASCADE'), primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=func.now())


class DeckRating(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), primary_key=True)
    # Preview averages filter by content across all raters.
    deck_id = db.Column(db.Integer, db.ForeignKey('deck.deck_id', ondelete='CASCADE'), primary_key=True, index=True)
    rating = db.Column(db.Integer, nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (CheckConstraint('rating BETWEEN 1 AND 5', name='ck_deck_rating_range'),)


class DeckReport(db.Model):
    report_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), nullable=False, index=True)
    deck_id = db.Column(db.Integer, db.ForeignKey('deck.deck_id', ondelete='CASCADE'), nullable=False, index=True)
    reason = db.Column(db.String(30), nullable=False)
    detail = db.Column(db.String(500), nullable=True)
    status = db.Column(db.String(20), nullable=False, default='open', server_default=db.text("'open'"), index=True)
    resolved_by = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='SET NULL'), nullable=True, index=True)
    resolved_at = db.Column(db.DateTime, nullable=True)
    resolution_note = db.Column(db.String(500), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=func.now())
    deck = db.relationship('Deck')
    reporter = db.relationship('User', foreign_keys=[user_id])
    resolver = db.relationship('User', foreign_keys=[resolved_by])

    __table_args__ = (
        CheckConstraint(
            "reason IN ('spam', 'copyright', 'inaccurate', 'other')",
            name='ck_deck_report_reason',
        ),
        CheckConstraint(
            "status IN ('open', 'resolved', 'dismissed')",
            name='ck_deck_report_status',
        ),
        db.Index('ix_deck_report_status_created_at', 'status', 'created_at'),
    )


class CuratedCollection(db.Model):
    slug = db.Column(db.String(110), nullable=False, unique=True)
    collection_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    owned_by = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(500), nullable=True)
    # Match the optional comma-separated tags used by decks and quizzes.
    tags = db.Column(db.String(255), nullable=True)
    is_public = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text('false'))
    created_at = db.Column(db.DateTime, nullable=False, server_default=func.now())
    owner = db.relationship('User')
    entries = db.relationship(
        'CuratedCollectionDeck', backref='collection', lazy=True,
        cascade='all, delete-orphan', passive_deletes=True,
        order_by='CuratedCollectionDeck.position',
    )


class CuratedCollectionDeck(db.Model):
    collection_id = db.Column(db.Integer, db.ForeignKey('curated_collection.collection_id', ondelete='CASCADE'), primary_key=True)
    deck_id = db.Column(db.Integer, db.ForeignKey('deck.deck_id', ondelete='CASCADE'), primary_key=True)
    position = db.Column(db.Integer, nullable=False, default=1, server_default=db.text('1'))
    deck = db.relationship('Deck')

    __table_args__ = (CheckConstraint('position > 0', name='ck_curated_collection_position'),)


class CollectionRating(db.Model):
    """One independent star rating per learner and public collection."""
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), primary_key=True)
    # Look up all ratings for one public collection without scanning every user.
    collection_id = db.Column(
        db.Integer,
        db.ForeignKey('curated_collection.collection_id', ondelete='CASCADE'),
        primary_key=True,
        index=True,
    )
    rating = db.Column(db.Integer, nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (CheckConstraint('rating BETWEEN 1 AND 5', name='ck_collection_rating_range'),)


# Card question plus one or more answers.
class Card(db.Model):
    card_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    deck_id = db.Column(db.Integer, db.ForeignKey('deck.deck_id', ondelete='CASCADE'), nullable=False, index=True)
    question = db.Column(db.Text, nullable=False)
    position = db.Column(db.Integer, nullable=False)
    answers = db.relationship('CardAnswer', backref='card', lazy=True, cascade='all, delete-orphan', passive_deletes=True)
    mastery_progress = db.relationship('CardMasteryProgress', backref='card', lazy=True, cascade='all, delete-orphan', passive_deletes=True)

    __table_args__ = (
        db.Index('ix_card_deck_id_position', 'deck_id', 'position'),
        db.UniqueConstraint('deck_id', 'position', name='uq_card_deck_position'),
        CheckConstraint('position > 0', name='ck_card_position_positive'),
    )


class CardAnswer(db.Model):
    answer_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    card_id = db.Column(db.Integer, db.ForeignKey('card.card_id', ondelete='CASCADE'), nullable=False, index=True)
    answer = db.Column(db.Text, nullable=False)
    match_progress = db.relationship('MatchPairProgress', backref='answer', lazy=True, cascade='all, delete-orphan', passive_deletes=True)


# Progress-tracking models.
class CardStar(db.Model):
    # A learner's stars never change the shared deck.
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), primary_key=True)
    card_id = db.Column(db.Integer, db.ForeignKey('card.card_id', ondelete='CASCADE'), primary_key=True)


class PracticeTotal(db.Model):
    """Compact account totals, independent of deck edits."""
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), primary_key=True)
    mode = db.Column(db.String(24), primary_key=True)
    attempts = db.Column(db.Integer, nullable=False)
    correct = db.Column(db.Integer, nullable=False)


class ExamPlan(db.Model):
    """One private study window per learner and deck."""
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), primary_key=True)
    deck_id = db.Column(db.Integer, db.ForeignKey('deck.deck_id', ondelete='CASCADE'), primary_key=True)
    start_date = db.Column(db.Date, nullable=False)
    exam_date = db.Column(db.Date, nullable=False)


class CardMasteryProgress(db.Model):
    progress_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), nullable=False, index=True)
    card_id = db.Column(db.Integer, db.ForeignKey('card.card_id', ondelete='CASCADE'), nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default='new', server_default=db.text("'new'"))
    understood_count = db.Column(db.Integer, nullable=False, default=0, server_default=db.text('0'))
    learning_count = db.Column(db.Integer, nullable=False, default=0, server_default=db.text('0'))
    dont_know_count = db.Column(db.Integer, nullable=False, default=0, server_default=db.text('0'))
    reviewed_count = db.Column(db.Integer, nullable=False, default=0, server_default=db.text('0'))
    last_rating = db.Column(db.String(20), nullable=True)
    next_review_at = db.Column(db.DateTime, nullable=True, index=True)
    interval_days = db.Column(db.Integer, nullable=False, default=0, server_default=db.text('0'))
    ease_factor = db.Column(db.Float, nullable=False, default=2.5, server_default=db.text('2.5'))
    lapse_count = db.Column(db.Integer, nullable=False, default=0, server_default=db.text('0'))
    updated_at = db.Column(db.DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
    created_at = db.Column(db.DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        db.UniqueConstraint('user_id', 'card_id', name='uq_card_mastery_user_card'),
        CheckConstraint("status IN ('new', 'learning', 'mastered', 'unknown')", name='ck_card_mastery_status'),
        CheckConstraint('understood_count >= 0', name='ck_card_mastery_understood_nonnegative'),
        CheckConstraint('learning_count >= 0', name='ck_card_mastery_learning_nonnegative'),
        CheckConstraint('dont_know_count >= 0', name='ck_card_mastery_dont_know_nonnegative'),
        CheckConstraint('reviewed_count >= 0', name='ck_card_mastery_reviewed_nonnegative'),
        CheckConstraint("last_rating IS NULL OR last_rating IN ('understood', 'still_learning', 'dont_know')", name='ck_card_mastery_last_rating'),
        CheckConstraint('interval_days >= 0', name='ck_card_mastery_interval_nonnegative'),
        CheckConstraint('ease_factor >= 1.3', name='ck_card_mastery_ease_minimum'),
        CheckConstraint('lapse_count >= 0', name='ck_card_mastery_lapse_nonnegative'),
    )


class MatchPairProgress(db.Model):
    progress_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), nullable=False, index=True)
    answer_id = db.Column(db.Integer, db.ForeignKey('card_answer.answer_id', ondelete='CASCADE'), nullable=False, index=True)
    correct_count = db.Column(db.Integer, nullable=False, default=0, server_default=db.text('0'))
    incorrect_count = db.Column(db.Integer, nullable=False, default=0, server_default=db.text('0'))
    last_outcome = db.Column(db.String(20), nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
    created_at = db.Column(db.DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        db.UniqueConstraint('user_id', 'answer_id', name='uq_match_pair_user_answer'),
        CheckConstraint('correct_count >= 0', name='ck_match_pair_correct_nonnegative'),
        CheckConstraint('incorrect_count >= 0', name='ck_match_pair_incorrect_nonnegative'),
        CheckConstraint("last_outcome IS NULL OR last_outcome IN ('correct', 'incorrect')", name='ck_match_pair_last_outcome'),
    )

# Quiz authoring models.
class Quiz(db.Model):
    slug = db.Column(db.String(110), nullable=False, unique=True)
    quiz_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    owned_by = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), nullable=False, index=True)
    title = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=True)
    tags = db.Column(db.String(255), nullable=True)
    is_public = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text('false'), index=True)
    is_suspended = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text('false'))
    questions = db.relationship('QuizQuestion', backref='quiz', lazy=True, cascade='all, delete-orphan', passive_deletes=True)
    collaborators = db.relationship('QuizCollaborator', backref='quiz', lazy=True, cascade='all, delete-orphan', passive_deletes=True)
    share_links = db.relationship('QuizShareLink', backref='quiz', lazy=True, cascade='all, delete-orphan', passive_deletes=True)

    __table_args__ = (
        CheckConstraint('is_public IS TRUE OR is_public IS FALSE', name='ck_quiz_is_public_boolean'),
        CheckConstraint('is_suspended IS TRUE OR is_suspended IS FALSE', name='ck_quiz_is_suspended_boolean'),
    )


class QuizCollaborator(db.Model):
    quiz_id = db.Column(db.Integer, db.ForeignKey('quiz.quiz_id', ondelete='CASCADE'), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=func.now())
    user = db.relationship('User')


class QuizShareLink(db.Model):
    token = db.Column(db.String(64), primary_key=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey('quiz.quiz_id', ondelete='CASCADE'), nullable=False, index=True)
    permission = db.Column(db.String(10), nullable=False, default='view', server_default=db.text("'view'"))
    created_at = db.Column(db.DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint("permission IN ('view', 'copy')", name='ck_quiz_share_link_permission'),
    )


class QuizFavorite(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), primary_key=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey('quiz.quiz_id', ondelete='CASCADE'), primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=func.now())


class QuizRating(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), primary_key=True)
    # Preview averages filter by content across all raters.
    quiz_id = db.Column(db.Integer, db.ForeignKey('quiz.quiz_id', ondelete='CASCADE'), primary_key=True, index=True)
    rating = db.Column(db.Integer, nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (CheckConstraint('rating BETWEEN 1 AND 5', name='ck_quiz_rating_range'),)


class QuizReport(db.Model):
    report_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), nullable=False, index=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey('quiz.quiz_id', ondelete='CASCADE'), nullable=False, index=True)
    reason = db.Column(db.String(30), nullable=False)
    detail = db.Column(db.String(500), nullable=True)
    status = db.Column(db.String(20), nullable=False, default='open', server_default=db.text("'open'"), index=True)
    resolved_by = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='SET NULL'), nullable=True, index=True)
    resolved_at = db.Column(db.DateTime, nullable=True)
    resolution_note = db.Column(db.String(500), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=func.now())
    quiz = db.relationship('Quiz')
    reporter = db.relationship('User', foreign_keys=[user_id])
    resolver = db.relationship('User', foreign_keys=[resolved_by])

    __table_args__ = (
        CheckConstraint(
            "reason IN ('spam', 'copyright', 'inaccurate', 'other')",
            name='ck_quiz_report_reason',
        ),
        CheckConstraint(
            "status IN ('open', 'resolved', 'dismissed')",
            name='ck_quiz_report_status',
        ),
        db.Index('ix_quiz_report_status_created_at', 'status', 'created_at'),
    )

class QuizQuestion(db.Model):
    question_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey('quiz.quiz_id', ondelete='CASCADE'), nullable=False, index=True)
    question = db.Column(db.Text, nullable=False)
    # Static uses fixed options; dynamic pulls distractors from other quiz questions.
    type = db.Column(db.String(50), nullable=False, default='dynamic', server_default=db.text("'dynamic'"))
    # Choice questions render options; typed questions grade an entered answer.
    answer_mode = db.Column(db.String(16), nullable=False, default='choice', server_default=db.text("'choice'"))
    pool = db.Column(db.String(80), nullable=True, index=True)
    explanation = db.Column(db.Text, nullable=True)
    options = db.relationship('QuizOption', backref='question', lazy=True, cascade='all, delete-orphan', passive_deletes=True)

    __table_args__ = (
        CheckConstraint("type IN ('dynamic', 'static')", name='ck_quiz_question_type'),
        CheckConstraint("answer_mode IN ('choice', 'typed')", name='ck_quiz_question_answer_mode'),
    )

class QuizOption(db.Model):
    option_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    question_id = db.Column(db.Integer, db.ForeignKey('quiz_question.question_id', ondelete='CASCADE'), nullable=False, index=True)
    text = db.Column(db.Text, nullable=False)
    is_correct = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text('false'))

    __table_args__ = (
        CheckConstraint('is_correct IS TRUE OR is_correct IS FALSE', name='ck_quiz_option_is_correct_boolean'),
    )


# Runtime quiz-session storage.
class QuizAttempt(db.Model):
    attempt_token = db.Column(db.String(64), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='SET NULL'), nullable=True, index=True)
    session_id = db.Column(db.String(64), nullable=True, index=True)
    correct_answers_json = db.Column(db.Text, nullable=False)
    question_count = db.Column(db.Integer, nullable=False)
    time_limit_seconds = db.Column(db.Integer, nullable=True)
    deadline_at = db.Column(db.DateTime, nullable=True)
    display_questions_json = db.Column(db.Text, nullable=True)
    saved_answers_json = db.Column(db.Text, nullable=False, default='{}', server_default=db.text("'{}'"))
    finalized_at = db.Column(db.DateTime, nullable=True)
    final_result_json = db.Column(db.Text, nullable=True)
    source_type = db.Column(db.String(10), nullable=True)
    source_id = db.Column(db.Integer, nullable=True)
    source_title = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=func.now(), index=True)

    __table_args__ = (
        CheckConstraint('question_count > 0', name='ck_quiz_attempt_question_count_positive'),
        CheckConstraint(
            "source_type IS NULL OR source_type IN ('deck', 'custom')",
            name='ck_quiz_attempt_source_type',
        ),
    )


class QuizResult(db.Model):
    result_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    attempt_token = db.Column(db.String(64), nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='CASCADE'), nullable=False, index=True)
    source_type = db.Column(db.String(10), nullable=False)
    source_id = db.Column(db.Integer, nullable=False)
    source_title = db.Column(db.String(255), nullable=False)
    score = db.Column(db.Integer, nullable=False)
    question_count = db.Column(db.Integer, nullable=False)
    timed_out = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text('false'))
    question_results_json = db.Column(db.Text, nullable=False)
    completed_at = db.Column(db.DateTime, nullable=False, server_default=func.now(), index=True)

    __table_args__ = (
        CheckConstraint("source_type IN ('deck', 'custom')", name='ck_quiz_result_source_type'),
        CheckConstraint('question_count > 0', name='ck_quiz_result_question_count_positive'),
        CheckConstraint('score >= 0 AND score <= question_count', name='ck_quiz_result_score_range'),
        CheckConstraint('timed_out IS TRUE OR timed_out IS FALSE', name='ck_quiz_result_timed_out_boolean'),
        db.Index('ix_quiz_result_user_completed_at', 'user_id', 'completed_at'),
        db.Index('ix_quiz_result_source', 'source_type', 'source_id'),
        db.Index('ux_quiz_result_attempt_token', 'attempt_token', unique=True),
    )


# ``db.create_all()`` is used by the lightweight local/test setup.  Deployed
# databases use the equivalent Alembic migration; this hook is not run during
# application construction or ordinary requests.
register_metadata_hooks(db.metadata)


@event.listens_for(User, 'before_insert')
@event.listens_for(User, 'before_update')
def _populate_canonical_identity(_mapper, _connection, user):
    """Keep direct ORM writes subject to the same identity and recovery policy as services."""
    user.username = display_username(user.username)
    user.canonical_username = canonical_username(user.username)
    user.canonical_email = canonical_email(user.email)
    user.recovery_email_digest = recovery_email_digest(user.canonical_email)


class SamplePublication(db.Model):
    """Keep import IDs after deletion so restarts never restore removed content."""
    sample_id = db.Column(db.String(100), primary_key=True)
    fingerprint = db.Column(db.String(64), nullable=False)
    owner_id = db.Column(db.Integer, db.ForeignKey('user.user_id', ondelete='SET NULL'))
    deck_id = db.Column(db.Integer, db.ForeignKey('deck.deck_id', ondelete='SET NULL'))
    quiz_id = db.Column(db.Integer, db.ForeignKey('quiz.quiz_id', ondelete='SET NULL'))
    collection_id = db.Column(db.Integer, db.ForeignKey('curated_collection.collection_id', ondelete='SET NULL'))


class ReservedLink(db.Model):
    # Independent of content lifetimes, including account deletion.
    digest = db.Column(db.String(64), primary_key=True)


@event.listens_for(Deck, 'before_insert')
@event.listens_for(Quiz, 'before_insert')
@event.listens_for(CuratedCollection, 'before_insert')
def _assign_permanent_link(_mapper, connection, item):
    # Edits never regenerate an existing link.
    if isinstance(item, Deck):
        item.slug = reserve_slug(connection, 'flashcards', item.description)
    elif isinstance(item, Quiz):
        item.slug = reserve_slug(connection, 'quiz', item.title)
    else:
        item.slug = reserve_slug(connection, 'collection', item.title)

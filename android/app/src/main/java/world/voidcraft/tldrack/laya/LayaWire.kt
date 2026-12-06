package world.voidcraft.tldrack.laya

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import world.voidcraft.tldrack.APP_JSON

// Wire shapes: owned by schemas/src/laya-review.ts (the RECENT list, answer, undo), schemas/src/agent-history.ts
// (ledger search + conversation) and schemas/src/topic-labels.ts — see the notes there.
// Hand-written, and only the fields this app reads: APP_JSON's `ignoreUnknownKeys` drops the rest, the same
// lenience the schemas' default strip gives a newer bridge. The enum NAMES are the wire values.

/** The three marks a turn end can draw on the rack: ✅ done · 💬 reply (unsure) · ⚠️ open. */
@Serializable
enum class Band { done, reply, open }

/** An answer's second half. Beside OPEN: the turn waited on the operator (`you`), or only on its own work (`running`).
 *  Beside DONE: `read`, the agent is done but its answer is the operator's to read (schemas/src/laya-review.ts
 *  `REVIEW_NEEDS` owns why). A name missing here fails the whole page's decode, so this list follows the wire's. */
@Serializable
enum class Needs { you, running, read }

@Serializable
enum class ReviewAnswer { agree, flip, skip }

@Serializable
enum class Cut { open, done }

/**
 * A live operator answer. `open` is null on a skip; `needs` is absent from a bridge older than the three-way grade.
 * `key` is the text's key on every route (`review_log.answer_ref`). It is nullable only for a bridge older than that
 * fix, and nothing here reads it, because the row's own `key` is the same value.
 */
@Serializable
data class AnswerRef(
    val answer_id: String,
    val key: String? = null,
    val answer: ReviewAnswer,
    val open: Boolean? = null,
    val needs: Needs? = null,
)

/** The cut p sits nearest, and p minus it. */
@Serializable
data class Edge(val cut: Cut, val delta: Double)

/** One live verdict. `mark` is what the rack drew; `band` is where p falls at today's ✅ cut, and what RIGHT/WRONG grade against. */
@Serializable
data class RecentRow(
    val key: String,
    val decision_id: String,
    val at: String,
    /** The rack session (its tmux name) the verdict was recorded under. */
    val subject: String? = null,
    val p: Double,
    val mark: Band,
    val band: Band,
    val edge: Edge? = null,
    val text: String = "",
    /** Null: no current card holds the text, so it cannot be answered. */
    val reference_open: Boolean? = null,
    val operator: AnswerRef? = null,
    /** The agent conversation (its session id) the verdict was recorded in; absent on an old verdict. */
    val conversation: String? = null,
    /** `text` as Laya read it, part by part; null when the verdict did not split it, absent from an older bridge. */
    val read: ReviewRead? = null,
) {
    /** The reply Laya read: what the message is looked up by and previewed as. A state that holds a request opens
     *  with it, so the whole `text` would find the operator's prompt, not the closing. */
    val reply: String get() = read?.reply ?: text
}

/** The parts of a verdict's text (`reviewReadSchema`: owned by plugins/laya/laya_bridge/review_data.py `read_of` — see
 *  the note there). Only the reply is read here; the rest rides `ignoreUnknownKeys`. */
@Serializable
data class ReviewRead(val reply: String)

/** The part of a page's `summary` this app reads: `next` is the cursor of the page after it (`?after=`), null at the end. */
@Serializable
data class RecentSummary(val next: String? = null)

/** GET /plugin/laya/review/recent. `summary` is absent from a bridge that predates it. */
@Serializable
data class RecentPage(
    val surface: String? = null,
    val rows: List<RecentRow>,
    val summary: RecentSummary? = null,
)

/** Every refusal's readable half: the laya envelope, the bridge's `{error}` and phone-link's `{ok:false, error}` alike. */
@Serializable
data class Envelope(
    val ok: Boolean? = null,
    val message: String? = null,
    val code: String? = null,
    val error: String? = null,
    val hint: String? = null,
)

@Serializable
data class ReviewReference(val open: Boolean)

/** Only the card's reference: `reference_changed` hands back a fresh card, and what AGREE now agrees with is all the list needs. */
@Serializable
data class ReviewCard(val reference: ReviewReference)

/** POST /review/answer and /review/undo, and their 409 bodies: `already_answered` carries `answer`, `reference_changed` a `card`. */
@Serializable
data class ReviewResult(
    val message: String = "",
    val answer: AnswerRef? = null,
    val card: ReviewCard? = null,
)

/** Strict on the server: exactly these fields, and `needs` only on an answer that records OPEN. */
@Serializable
data class AnswerRequest(
    val surface: String,
    val key: String,
    val answer: ReviewAnswer,
    val reference_open: Boolean,
    val needs: Needs? = null,
)

@Serializable
data class UndoRequest(val surface: String, val answer_id: String)

@Serializable
data class HistoryHit(
    val file_id: Long,
    val seq: Int,
    val ts: Double? = null,
    val role: String,
)

@Serializable
data class HistorySearch(
    val hits: List<HistoryHit>,
    val next_offset: Int? = null,
)

@Serializable
data class HistoryMessage(
    val seq: Int,
    val role: String,
    val text: String,
)

@Serializable
data class HistorySession(
    val title: String? = null,
    val cwd: String? = null,
)

/** `first_user` is three-state on the wire (absent on an older bridge, null, or the message): `ledger_page` reads the key's presence. */
@Serializable
data class HistoryConversation(
    val session: HistorySession,
    val messages: List<HistoryMessage>,
    val first_user: HistoryMessage? = null,
    val before: Int? = null,
)

/**
 * One `/ledger/conversation` body as the wire said it. Only the key's presence tells an older bridge (no `first_user`
 * at all: Unknown) from a session whose start holds no request (`null`: None). Throws kotlinx's
 * `SerializationException` (an `IllegalArgumentException`) on a body of another shape.
 */
fun ledger_page(raw: JsonObject): LedgerPage {
    val page = APP_JSON.decodeFromJsonElement(HistoryConversation.serializer(), raw)
    val said = page.first_user
    val first_user = when {
        "first_user" !in raw -> FirstUser.Unknown
        said == null -> FirstUser.None
        else -> FirstUser.Found(said)
    }
    return LedgerPage(page.session.title, page.session.cwd, page.messages, first_user, page.before)
}

// ── GET /ledger/threads: one join a page (schemas/src/agent-history.ts `history_threads_schema`) ──

/** A message the join clipped: `chars` is its full length when `text` was cut. */
@Serializable
data class HistoryClip(
    val seq: Int,
    val ts: Double? = null,
    val role: String = "",
    val text: String,
    val chars: Int? = null,
)

/** One verdict's turn. Every field past `status` is null unless `status` is `linked`. A status this app does not know
 *  reads as not linked, so a newer bridge never fails the page's decode. */
@Serializable
data class HistoryTurn(
    val status: String,
    val thread: String? = null,
    val conversation: String? = null,
    val file_id: Long? = null,
    val closing_seq: Int? = null,
    val human_ordinal: Int? = null,
    val woke_by: String? = null,
    /** The turn's opening message, whoever wrote it. */
    val request: HistoryClip? = null,
    /** The operator's last prompt at or before this turn. */
    val ask: HistoryClip? = null,
    /** The closing message's end, cut at a line boundary. */
    val closing_tail: String? = null,
) {
    val linked: Boolean get() = status == "linked"
}

/** One thread's header: the same for every turn in it. */
@Serializable
data class HistoryThread(
    val thread: String,
    val title: String? = null,
    val first_user: HistoryClip? = null,
    val started_at: Double? = null,
    val cwd: String? = null,
    val branch: String? = null,
    val human_turns: Int? = null,
    val resumed: Int = 0,
)

@Serializable
data class HistoryThreads(
    /** By Laya decision id (`d=`). */
    val decisions: Map<String, HistoryTurn> = emptyMap(),
    /** Raw conversation id (`c=`) → its thread; null while the ledger has not indexed it. */
    val conversations: Map<String, String?> = emptyMap(),
    val threads: Map<String, HistoryThread> = emptyMap(),
)

@Serializable
data class TopicNamed(
    /** The topic label that call settled on: what `shown` reads while nothing has replaced it. */
    val name: String? = null,
    /** Epoch seconds of the topic call that named the session now wearing this tmux name. */
    val at: Double,
)

/** GET /topic-labels: `shown` is what the rack draws for the session RIGHT NOW. */
@Serializable
data class TopicView(
    val named: TopicNamed? = null,
    val shown: String? = null,
)

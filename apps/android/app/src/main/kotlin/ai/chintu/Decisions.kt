package ai.chintu

import android.app.KeyguardManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Bundle
import ai.chintu.core.CardBoard
import org.json.JSONObject

/**
 * Board decisions (contract: Decision, DecisionsPage, DecisionAnswer) outside the board page: polling for new ones,
 * one grouped notification per poll with Approve and Deny on each decision, and answering from those buttons.
 * Nothing here runs unless the gateway's /api/v1/info lists "board" in features.
 */
object Decisions {
    const val CHANNEL = "chintu-decisions"
    private const val CHANNEL_RESULTS = "chintu-results"
    private const val GROUP = "ai.chintu.decisions"
    private const val SUMMARY_ID = 43
    const val ACTION_ANSWER = "ai.chintu.action.ANSWER_DECISION"
    /** Opens the app on the Cards board: decision notifications, and an approve that needs the phone unlocked. */
    const val ACTION_OPEN_BOARD = "ai.chintu.action.OPEN_BOARD"
    private const val EXTRA_DECISION = "ai.chintu.decision"
    private const val EXTRA_GATEWAY = "ai.chintu.gateway"

    class Poll(val fresh: List<JSONObject>, val pending: Int)

    fun channel(context: Context) {
        context.getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(CHANNEL, "Decisions waiting on you", NotificationManager.IMPORTANCE_HIGH)
                .apply { description = "A card or an agent's result waits for your approve or deny" })
    }

    /** True only when the gateway says the board is on; an older gateway (no features) means false. */
    fun boardOn(info: JSONObject): Boolean {
        val features = info.optJSONArray("features") ?: return false
        return (0 until features.length()).any { features.optString(it) == "board" }
    }

    fun locked(context: Context): Boolean = context.getSystemService(KeyguardManager::class.java)?.isDeviceLocked ?: true

    private fun prefs(context: Context) = context.getSharedPreferences("chintu-board", Context.MODE_PRIVATE)
    private fun seqKey(gateway: String) = "seq:$gateway"

    /** Decisions pending and newer than the last poll on this phone for this computer; advances the cursor. */
    fun poll(context: Context, gateway: String, api: GatewayApi): Poll {
        val last = prefs(context).getLong(seqKey(gateway), 0L)
        val page = api.call("GET", "/api/v1/decisions?state=pending&after=$last&limit=50")
        val array = page.getJSONArray("decisions")
        val values = (0 until array.length()).map { array.getJSONObject(it) }
        val plain = values.map { intArrayOf(it.optInt("seq"), if (it.optString("state") == "pending") 1 else 0) }
        val fresh = CardBoard.fresh(plain, last).map { values[it] }
        prefs(context).edit().putLong(seqKey(gateway), CardBoard.lastSeq(plain, last)).apply()
        return Poll(fresh, page.optInt("pending", fresh.size))
    }

    /**
     * What cards did without a decision to make: finished, failed, or new from the owner's rules. The first time a
     * computer is asked, this only remembers where it is, so old news is never announced. An older gateway has none.
     */
    fun announce(context: Context, gateway: String, computer: String, api: GatewayApi): Boolean {
        val key = "notice:$gateway"
        val known = prefs(context).contains(key)
        val last = prefs(context).getLong(key, 0L)
        val page = try { api.call("GET", "/api/v1/notices?after=$last&limit=${if (known) 50 else 1}") }
            catch (failure: ApiFailure) { if (failure.status == 404) return false else throw failure }
        val array = page.getJSONArray("notices")
        val fresh = if (known) (0 until array.length()).map { array.getJSONObject(it) } else emptyList()
        val next = if (known) fresh.maxOfOrNull { it.getLong("seq") } ?: last else page.getLong("last_seq")
        prefs(context).edit().putLong(key, next).apply()
        if (fresh.isEmpty()) return false
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel(CHANNEL_RESULTS, "Finished cards", NotificationManager.IMPORTANCE_DEFAULT)
            .apply { description = "A card finished or failed, or your rules made new cards" })
        try {
            fresh.forEach { notice ->
                val id = CardBoard.notificationId("notice:$gateway:${notice.getLong("seq")}")
                val text = notice.optString("text")
                val hidden = Notification.Builder(context, CHANNEL_RESULTS).setSmallIcon(R.drawable.chintu_icon)
                    .setContentTitle("News from your cards").setContentText("Unlock to see details")
                    .setContentIntent(openBoard(context, gateway, id)).build()
                manager.notify(id, Notification.Builder(context, CHANNEL_RESULTS).setSmallIcon(R.drawable.chintu_icon)
                    .setContentTitle(CardBoard.noticeTitle(notice.optString("kind"), notice.optString("title")))
                    .setContentText(text.ifBlank { computer }.take(160)).setStyle(Notification.BigTextStyle().bigText(text.take(1200)))
                    .setSubText(computer).setAutoCancel(true).setVisibility(Notification.VISIBILITY_PRIVATE).setPublicVersion(hidden)
                    .setContentIntent(openBoard(context, gateway, id)).build())
            }
        } catch (_: SecurityException) { /* notifications are off for Chintu */ }
        return true
    }

    fun answer(api: GatewayApi, decisionId: String, approve: Boolean, unlocked: Boolean, note: String = ""): JSONObject =
        api.call("POST", "/api/v1/decisions/$decisionId/answer",
            JSONObject().put("answer", if (approve) "approve" else "deny").put("unlocked", unlocked)
                .apply { if (note.isNotBlank()) put("note", note.take(1000)) }.toString())

    private fun openBoard(context: Context, gateway: String, code: Int): PendingIntent = PendingIntent.getActivity(context, code,
        Intent(context, MainActivity::class.java).setAction(ACTION_OPEN_BOARD).putExtra("gateway", gateway)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

    private fun answerIntent(context: Context, gateway: String, decision: JSONObject, approve: Boolean): PendingIntent {
        val id = decision.getString("decision_id")
        val needsUnlock = decision.optJSONObject("policy")?.optBoolean("needs_unlock") ?: false
        val code = CardBoard.notificationId(id) * 2 + if (approve) 1 else 0
        // An approve that needs the phone unlocked is done in the app: the system asks for the unlock to open it, and
        // Android 12 does not let a receiver behind a notification button open an activity.
        if (approve && needsUnlock) return openBoard(context, gateway, code)
        return PendingIntent.getBroadcast(context, code, Intent(context, DecisionReceiver::class.java).setAction(ACTION_ANSWER)
            .putExtra("gateway", gateway).putExtra("decision", id).putExtra("approve", approve)
            .putExtra("needs_unlock", needsUnlock).putExtra("title", decision.optString("title")),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
    }

    private fun publicVersion(context: Context, gateway: String): Notification =
        Notification.Builder(context, CHANNEL).setSmallIcon(R.drawable.chintu_icon)
            .setContentTitle("Chintu needs a decision").setContentText("Unlock to see details")
            .setContentIntent(openBoard(context, gateway, 0)).build()

    /** One grouped notification for this poll: a child per decision with its own Approve and Deny, under a summary. */
    fun notify(context: Context, gateway: String, computer: String, fresh: List<JSONObject>) {
        if (fresh.isEmpty()) return
        channel(context)
        val manager = context.getSystemService(NotificationManager::class.java)
        try {
            fresh.forEach { decision ->
                val id = decision.getString("decision_id")
                val title = decision.optString("title").ifBlank { "A decision is waiting" }
                val detail = decision.optString("detail")
                val needsUnlock = decision.optJSONObject("policy")?.optBoolean("needs_unlock") ?: false
                val child = Notification.Builder(context, CHANNEL).setSmallIcon(R.drawable.chintu_icon)
                    .setContentTitle(title).setContentText(detail.ifBlank { computer }.take(160))
                    .setStyle(Notification.BigTextStyle().bigText((detail.ifBlank { "" } + "\n$computer").trim().take(1200)))
                    .setSubText(computer).setGroup(GROUP).setAutoCancel(true)
                    .setVisibility(Notification.VISIBILITY_PRIVATE).setPublicVersion(publicVersion(context, gateway))
                    .setContentIntent(openBoard(context, gateway, CardBoard.notificationId(id)))
                    .addExtras(Bundle().apply { putString(EXTRA_DECISION, id); putString(EXTRA_GATEWAY, gateway) })
                    .addAction(Notification.Action.Builder(android.graphics.drawable.Icon.createWithResource(context, R.drawable.chintu_icon), if (needsUnlock) "Approve (unlock)" else "Approve",
                        answerIntent(context, gateway, decision, true)).build())
                    .addAction(Notification.Action.Builder(android.graphics.drawable.Icon.createWithResource(context, R.drawable.chintu_icon), "Deny", answerIntent(context, gateway, decision, false)).build())
                    .build()
                manager.notify(CardBoard.notificationId(id), child)
            }
            summarise(context, gateway, fresh.associate { CardBoard.notificationId(it.getString("decision_id")) to
                it.optString("title").ifBlank { "A decision is waiting" } })
        } catch (_: SecurityException) { /* notifications are off for Chintu */ }
    }

    /** Keeps the summary in step with the decisions still shown; removes it with the last one. */
    private fun summarise(context: Context, gateway: String, posted: Map<Int, String>) {
        val manager = context.getSystemService(NotificationManager::class.java)
        // Just-posted children may not be listed as active yet, so they are counted from what was posted.
        val shown = manager.activeNotifications.filter { it.notification.group == GROUP && it.id != SUMMARY_ID }
            .associate { it.id to (it.notification.extras.getCharSequence(Notification.EXTRA_TITLE)?.toString() ?: "") } + posted
        if (shown.isEmpty()) { manager.cancel(SUMMARY_ID); return }
        val target = gateway
        val style = Notification.InboxStyle()
        shown.values.take(5).forEach { style.addLine(it) }
        val count = shown.size
        val text = if (count == 1) "1 decision is waiting" else "$count decisions are waiting"
        val summary = Notification.Builder(context, CHANNEL).setSmallIcon(R.drawable.chintu_icon)
            .setContentTitle(text).setContentText("Approve or deny on the notification, or open Cards")
            .setStyle(style.setSummaryText("Waiting on you")).setGroup(GROUP).setGroupSummary(true).setAutoCancel(true)
            .setVisibility(Notification.VISIBILITY_PRIVATE).setPublicVersion(publicVersion(context, target))
            .setContentIntent(openBoard(context, target, SUMMARY_ID)).build()
        try { manager.notify(SUMMARY_ID, summary) } catch (_: SecurityException) { }
    }

    /** The decision was answered (here, in the app or elsewhere): its notification goes. */
    fun cancel(context: Context, decisionId: String) {
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.cancel(CardBoard.notificationId(decisionId))
        if (manager.activeNotifications.none { it.notification.group == GROUP && it.id != SUMMARY_ID }) manager.cancel(SUMMARY_ID)
    }

    /**
     * Removes notifications of this computer's decisions that are no longer pending, after the board has its full list.
     * Another computer's decisions are not in that list, so their notifications stay.
     */
    fun prune(context: Context, gateway: String, pending: Set<String>) {
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.activeNotifications.filter { it.notification.group == GROUP && it.id != SUMMARY_ID }.forEach {
            val id = it.notification.extras.getString(EXTRA_DECISION)
            val from = it.notification.extras.getString(EXTRA_GATEWAY)
            if (id != null && from == gateway && id !in pending) manager.cancel(it.id)
        }
        if (manager.activeNotifications.none { it.notification.group == GROUP && it.id != SUMMARY_ID }) manager.cancel(SUMMARY_ID)
    }

    /** Replaces a decision's notification with a line and no buttons; tapping it opens the board. */
    fun replace(context: Context, gateway: String, decisionId: String, title: String, text: String) {
        channel(context)
        val manager = context.getSystemService(NotificationManager::class.java)
        val notification = Notification.Builder(context, CHANNEL).setSmallIcon(R.drawable.chintu_icon)
            .setContentTitle(title.ifBlank { "Decision" }).setContentText(text).setStyle(Notification.BigTextStyle().bigText(text))
            .setGroup(GROUP).setAutoCancel(true).setVisibility(Notification.VISIBILITY_PRIVATE)
            .setPublicVersion(publicVersion(context, gateway)).setContentIntent(openBoard(context, gateway, CardBoard.notificationId(decisionId)))
            .addExtras(Bundle().apply { putString(EXTRA_DECISION, decisionId); putString(EXTRA_GATEWAY, gateway) }).build()
        try { manager.notify(CardBoard.notificationId(decisionId), notification) } catch (_: SecurityException) { }
    }
}

/** Approve and Deny on a decision notification. Answers with unlocked = the phone is not locked right now. */
class DecisionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Decisions.ACTION_ANSWER) return
        val gateway = intent.getStringExtra("gateway") ?: return
        val id = intent.getStringExtra("decision") ?: return
        val approve = intent.getBooleanExtra("approve", false)
        val needsUnlock = intent.getBooleanExtra("needs_unlock", false)
        val title = intent.getStringExtra("title").orEmpty()
        val locked = Decisions.locked(context)
        if (!CardBoard.answerFromNotification(approve, needsUnlock, locked)) {
            Decisions.replace(context, gateway, id, title, "Unlock your phone and open Chintu to approve this.")
            return
        }
        val pending = goAsync()
        Thread {
            try {
                val token = ClientStore(context, gateway).token() ?: error("not paired")
                Decisions.answer(GatewayApi(gateway, token, connectTimeoutMs = 4_000, readTimeoutMs = 4_000), id, approve, !locked)
                Decisions.cancel(context, id)
            } catch (failure: ApiFailure) {
                if (failure.status == 404 || failure.status == 409) Decisions.replace(context, gateway, id, title,
                    failure.serverMessage.ifBlank { "This decision was already answered or has changed. Open Cards to check." })
                else Decisions.replace(context, gateway, id, title, "Couldn't send your answer (${failure.code}). Open Cards to answer it.")
            } catch (_: Exception) {
                Decisions.replace(context, gateway, id, title, "Couldn't reach the computer. Open Cards to answer it.")
            } finally { pending.finish() }
        }.start()
    }
}

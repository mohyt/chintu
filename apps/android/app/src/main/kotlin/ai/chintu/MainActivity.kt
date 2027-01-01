package ai.chintu

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.InputType
import android.text.Editable
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.*
import ai.chintu.core.EventCursor
import ai.chintu.core.LiveOutbox
import ai.chintu.core.SubmissionGuard
import ai.chintu.core.AppAction
import ai.chintu.core.VoiceCommand
import ai.chintu.core.DestinationMatcher
import ai.chintu.core.ChatTranscript
import ai.chintu.core.AtariaBoard
import ai.chintu.core.ChatLabels
import ai.chintu.core.ConversationPolicy
import ai.chintu.core.ResumeAnswer
import ai.chintu.core.CardBoard
import ai.chintu.core.CardPhrase
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.Executors

/** The workspace a computer adds for its home folder when Full access is on (gateway config.HOME_FOLDER). */
private const val HOME_FOLDER = "home-folder"

class MainActivity : Activity() {
    private val ink = Color.rgb(244, 240, 255)
    private val muted = Color.rgb(150, 145, 174)
    private val accent = Color.rgb(199, 169, 255)
    private val base = Color.rgb(6, 3, 22)
    private val surface = Color.rgb(24, 17, 44)
    private val executor = Executors.newSingleThreadExecutor()
    private val handler = Handler(Looper.getMainLooper())
    private val preferences by lazy { getSharedPreferences("chintu-ui", MODE_PRIVATE) }
    private lateinit var computers: ComputerStore
    private lateinit var store: ClientStore
    private lateinit var guard: SubmissionGuard
    private lateinit var cursor: EventCursor
    private lateinit var speech: SpeechController
    private lateinit var audio: AudioRouteController
    private lateinit var avatar: ChintuAvatar
    private lateinit var transcript: EditText
    private lateinit var language: EditText
    private lateinit var status: TextView
    private lateinit var phaseLabel: TextView
    private lateinit var greetingLabel: TextView
    private lateinit var noteButton: Button
    /** Note mode streams each finished phrase to the daemon as a chunk until the owner taps ✎ again. */
    private var noteMode = false
    /** Owner paused dictation with the mic button; the watchdog must not restart listening until resumed. */
    private var notePaused = false
    private var noteTitle = ""
    /** "Recording note" banners: one on the home screen and one in every open sheet, so an open note is never hidden. */
    private val noteBanners = mutableListOf<TextView>()
    /** A question Chintu asked and is waiting on; the next utterance or a tap answers it (ResumeAnswer). */
    private var resumeQuestion: ResumeAnswer.Question? = null
    private var questionText = ""
    /** The owner's words held while the question is open, sent once it is answered. */
    private var heldInstruction: String? = null
    /** The chat the owner chose to continue after a long gap; the next send does not ask again. */
    private var gapConfirmedFor: String? = null
    private var askedOnOpen = false
    private val questionBars = mutableListOf<LinearLayout>()
    /** Tags seen on this computer's chats, for the Chats filter. */
    private var knownTags = emptyList<String>()
    private var noteId: String? = null
    private var noteWords = 0
    private var noteChunks = 0
    private var notePartial = ""
    private var noteSentWords = 0
    private val noteFlushInterval = 6000L
    /** Fixed-cadence flush: whatever new words the recogniser has heard since the last flush go to the daemon now. */
    private val noteFlush = object : Runnable {
        override fun run() {
            if (!noteMode) return
            flushNote(notePartial, final = false)
            // Self-healing: an open note always has the microphone on while the app is in front.
            if (!notePaused && foreground && !inDialog && !busy && !waitingForRoute && !speech.isListening && !speech.isSpeaking &&
                System.currentTimeMillis() - lastListenAttempt > 3000) requestListen()
            handler.postDelayed(this, noteFlushInterval)
        }
    }
    /** Live screen control: the owner keeps talking and the computer acts on each part (docs/14-screen-control.md). */
    private var liveEnabled = false
    private val liveSender = Executors.newSingleThreadExecutor()
    private var liveTask: String? = null
    private var liveWords: LiveOutbox? = null
    private lateinit var liveButton: Button
    private lateinit var liveBar: LinearLayout
    private lateinit var liveText: TextView
    private lateinit var activityButton: Button
    private lateinit var orbBadge: TextView
    private lateinit var activityList: LinearLayout
    private lateinit var activityStatus: TextView
    private lateinit var quiet: Switch
    private var olderEntries = mutableListOf<ActivityStore.Entry>()
    private var olderCursor: String? = null
    private var olderExhausted = false
    private fun activityStore() = ActivityStore(this, store.gateway)
    /** Voice output is allowed unless the owner muted replies or switched on quiet mode. */
    private fun speakingAllowed() = ::quiet.isInitialized && autoSpeech.isChecked && !quiet.isChecked
    /**
     * The agent's replies in this chat may be read aloud. A chat's 🔇 mutes only that chat's replies: Chintu still
     * answers voice commands and keeps listening.
     */
    private fun repliesAllowed() = speakingAllowed() && !chatMuted()
    private fun mutedChats(): Set<String> = preferences.getStringSet("muted_chats", emptySet()).orEmpty()
    private fun chatMuted() = store.conversation?.optString("conversation_id")?.let { it in mutedChats() } == true
    /** The chat's 🔊/🔇 mutes or unmutes the open chat; muting also stops what is being said. */
    private fun toggleChatMute() {
        val id = store.conversation?.optString("conversation_id").orEmpty()
        if (!autoSpeech.isChecked) {
            autoSpeech.isChecked = true; preferences.edit().putBoolean("auto_speech", true).apply()
            if (id.isNotEmpty() && chatMuted()) preferences.edit().putStringSet("muted_chats", mutedChats() - id).apply()
            updateMuteButton(); showStatus("Replies are read aloud again."); return
        }
        if (id.isEmpty()) { showStatus("Start a chat first, then mute it."); return }
        val muted = !chatMuted()
        // Keep the newest 200 muted chats; an archived chat's id is harmless if it stays.
        preferences.edit().putStringSet("muted_chats", if (muted) (mutedChats() + id).toList().takeLast(200).toSet() else mutedChats() - id).apply()
        if (muted && ::speech.isInitialized && speech.isSpeaking) speech.stopSpeaking()
        updateMuteButton()
        showStatus(if (muted) "This chat is muted. Its replies appear on screen only; I still answer your voice commands." else "This chat's replies are read aloud again.")
    }
    private fun updateMuteButton() {
        if (!::muteButton.isInitialized || !::autoSpeech.isInitialized) return
        val muted = !autoSpeech.isChecked || chatMuted()
        muteButton.text = if (muted) "🔇" else "🔊"
        muteButton.contentDescription = when {
            !autoSpeech.isChecked -> "Read replies aloud is off. Tap to turn it on"
            muted -> "This chat is muted. Tap to read its replies aloud"
            else -> "This chat's replies are read aloud. Tap to mute this chat"
        }
    }
    private var city: String? = null
    private var greeted = false
    private var suggestionIndex = 0
    /** Things people can say straight away; shown on the home screen instead of a generic prompt. */
    private val suggestions = listOf(
        "What's on my calendar tomorrow?",
        "Summarize my unread emails",
        "What did I miss in Slack today?",
        "What are my to-dos for today?",
        "Draft a reply to the last email from my manager",
        "Remind me to call home at six",
        "Any meetings I can skip this week?",
        "What's the weather for my commute?",
        "Find the deck I shared last week",
        "Give me a two-line brief before my next meeting",
    ).shuffled()
    private val rotateSuggestion = object : Runnable {
        override fun run() {
            if (!foreground) return
            if (avatar.phase == VoicePhase.IDLE && !busy && !noteMode) {
                suggestionIndex = (suggestionIndex + 1) % suggestions.size     // only the spoken greeting uses it
            }
            handler.postDelayed(this, 7000)
        }
    }
    private lateinit var output: TextView
    private lateinit var destinationLabel: TextView
    private lateinit var connectionLabel: TextView
    private lateinit var audioLabel: TextView
    private lateinit var runLabel: TextView
    private lateinit var mic: ImageButton
    private lateinit var audioButton: ImageButton
    private var audioPicker: android.app.Dialog? = null
    private var openAudioAfterPermission = false
    private lateinit var send: Button
    private lateinit var handsFree: Switch
    private lateinit var wakeWord: Switch
    private var wakeLaunch = false  // opened by the wake word: listen once the activity is visible
    private lateinit var autoSend: Switch
    private lateinit var online: Switch
    private lateinit var autoSpeech: Switch
    private lateinit var muteButton: Button
    private lateinit var audioList: LinearLayout
    private lateinit var computerList: LinearLayout
    private lateinit var discoveryList: LinearLayout
    private lateinit var discoveryStatus: TextView
    private lateinit var project: Spinner
    private lateinit var provider: Spinner
    private lateinit var profile: Spinner
    private lateinit var task: Spinner
    private val pages = mutableListOf<ViewGroup>()
    /** The chat sheet is a conversation surface: voice keeps working while it is open, unlike forms. */
    private var chatOpen = false
    private lateinit var chatLabel: TextView
    private lateinit var chatTitle: TextView
    private lateinit var chatSubtitle: TextView
    private lateinit var chatMessages: LinearLayout
    private lateinit var chatScroll: ScrollView
    /** Turns of the current conversation, oldest first, and each turn's streamed output (tool steps and reply text). */
    private var chatTurns = mutableListOf<JSONObject>()
    private val chatEvents = mutableMapOf<String, ChatTranscript>()
    /** Finished turns whose full output was fetched on request. */
    private val chatExpanded = mutableSetOf<String>()
    private var overlay: android.app.Dialog? = null
    /** Ataria's Today board (docs/13-ataria.md): shown when the connected computer has an Ataria engine. */
    private lateinit var todayButton: Button
    private var atariaEnabled = false
    /** The board (Cards, decisions, card phrases): only when the gateway lists "board" in /api/v1/info features. */
    private lateinit var cardsButton: Button
    private var boardEnabled = false
    private var decisionsPending = 0
    /** Open the Cards page once connected: a decision notification or an approve that needs the phone unlocked. */
    private var openBoardOnConnect = false
    /** A yes/no Chintu asked: a card read back from a phrase, an add_card decision, or a profile that allows more. */
    private sealed class CardQuestion {
        class Phrase(val card: CardPhrase) : CardQuestion()
        class Decision(val id: String, val needsUnlock: Boolean) : CardQuestion()
        class Profile(val wanted: String) : CardQuestion()
    }
    private var cardQuestion: CardQuestion? = null
    private var cardQuestionText = ""
    /** When the owner last spoke to Chintu; a voice chat is active for a few minutes after it. */
    private var lastVoiceAt = 0L
    private val decisionPoll = Runnable { pollDecisions() }
    /** Push channel for events (server-sent events); polling stays on as the safety net and takes over when it is down. */
    private var stream: EventStream? = null
    private var streamLive = false
    private var lastPollAt = 0L
    private val renderSoon = Runnable { if (chatOpen) renderChat() }
    private var sheet: android.app.Dialog? = null
    private var projects = emptyList<JSONObject>()
    private var capabilities = emptyList<JSONObject>()
    private var tasks = emptyList<JSONObject>()
    private var selectedComputer: Computer? = null
    private var discovered = emptyList<JSONObject>()
    @Volatile private var foreground = false
    private var polling = false
    private var busy = false
    private var connected = false
    private var epoch = 0
    private var lastReply = ""
    private var reviewPending = false
    private var inDialog = false
    private var rebuildingSelections = false
    private var settingTranscript = false
    private var lastAudioId: Int? = null
    private var waitingForRoute = false
    private var pendingReply: Pair<String, String>? = null
    private val routeTimeout = Runnable {
        if (waitingForRoute) {
            // Don't strand the user: Android brings up the headset link when capture starts, so listen anyway.
            waitingForRoute = false
            val tag = language.text.toString().trim()
            if (foreground && !inDialog && !busy && tag.isNotBlank() && !speech.isListening && !speech.isSpeaking) {
                showStatus("Audio device is slow to connect. Listening anyway."); speech.listen(online.isChecked, tag, dictation = noteMode && !notePaused)
            } else {
                handsFree.isChecked = false
                showStatus("The audio device hasn't finished connecting. Choose it again using the audio button.")
            }
        }
    }
    private val poll = Runnable { if (foreground && polling) pollEvents() }
    private val listenAgain = Runnable {
        if (foreground && handsFree.isChecked && !inDialog && !busy && !reviewPending &&
            !speech.isListening && !speech.isSpeaking) requestListen()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = base; window.navigationBarColor = base
        computers = ComputerStore(this)
        selectedComputer = computers.all().firstOrNull { it.url == computers.active }
        // A single saved computer is the obvious destination; select it instead of asking.
        if (selectedComputer == null) computers.all().singleOrNull()?.let { computers.activate(it.url); selectedComputer = it }
        store = ClientStore(this, selectedComputer?.url.orEmpty()); guard = SubmissionGuard(store); cursor = EventCursor(store.cursor)
        buildUi(savedInstanceState)
        speech = SpeechController(this, ::showStatus, ::onUtterance, ::setPhase,
            { avatar.level = it }, {
                if ((resumeQuestion != null || cardQuestion != null) && foreground) handler.postDelayed({ if ((resumeQuestion != null || cardQuestion != null) && foreground && !inDialog && !speech.isListening && !speech.isSpeaking) requestListen() }, 300)
                else scheduleListening()
            }, { retryable ->
                if (liveWords != null) {
                    if (retryable) handler.postDelayed({ if (liveWords != null && foreground) requestListen() }, retryDelay())
                    else endLive("Speech stopped, so Live ended.")
                    return@SpeechController
                }
                if (noteMode) { if (retryable && !notePaused) handler.postDelayed({ if (noteMode && !notePaused && foreground && !inDialog) requestListen() }, retryDelay()) else if (!retryable) showStatus("Speech stopped. Tap the mic to continue, or ✎ to finish."); return@SpeechController }
                if (!retryable) handsFree.isChecked = false
                else if (handsFree.isChecked) scheduleListening(1600)
                else if (autoRetries < 1) { autoRetries++; handler.postDelayed({ if (foreground && !inDialog) requestListen() }, retryDelay()) }
            })
        audio = AudioRouteController(this, ::audioChanged, ::showStatus)
        renderComputers(); updateDestination(); audioChanged()
        restoreOpenNote()
        handleWakeIntent(intent)
        if (intent?.action == Decisions.ACTION_OPEN_BOARD) {
            // Open the board of the computer the decision came from, not whichever one was chosen last.
            computers.all().firstOrNull { it.url == intent.getStringExtra("gateway") }?.let { computers.activate(it.url); selectedComputer = it }
            openBoardOnConnect = true
        }
        if (guard.pending() != null) showStatus("An instruction is waiting for a receipt. Retry it on this computer.")
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
    private fun shape(color: Int, radius: Int = 22, border: Int? = null) = GradientDrawable().apply {
        setColor(color); cornerRadius = dp(radius).toFloat(); border?.let { setStroke(dp(1), it) }
    }
    private fun column(parent: ViewGroup? = null, padding: Int = 0): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL; setPadding(dp(padding), dp(padding), dp(padding), dp(padding)); parent?.addView(this)
    }
    private fun gap(parent: ViewGroup, height: Int = 12) { parent.addView(View(this), ViewGroup.LayoutParams(1, dp(height))) }
    private fun label(parent: ViewGroup, text: String, size: Float = 15f, color: Int = ink, bold: Boolean = false): TextView = TextView(this).apply {
        this.text = text; textSize = size; setTextColor(color); if (bold) typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
        setLineSpacing(dp(3).toFloat(), 1f); parent.addView(this)
    }
    private fun card(parent: LinearLayout): LinearLayout = column(padding = 18).apply {
        background = shape(surface); parent.addView(this, LinearLayout.LayoutParams(-1, -2)); gap(parent)
    }
    private fun button(parent: ViewGroup, text: String, primary: Boolean = false, action: () -> Unit): Button = Button(this).apply {
        this.text = text; isAllCaps = false; textSize = 15f; minHeight = dp(48)
        setTextColor(if (primary) base else ink); background = shape(if (primary) accent else Color.rgb(38, 28, 61), 16)
        setPadding(dp(14), dp(10), dp(14), dp(10)); setOnClickListener { action() }
        parent.addView(this, ViewGroup.LayoutParams(-1, -2))
    }
    private fun pill(text: String, description: String, action: () -> Unit): Button = Button(this).apply {
        this.text = text; isAllCaps = false; textSize = 13f; setTextColor(ink); background = shape(Color.rgb(38, 28, 61), 20)
        setPadding(dp(12), 0, dp(12), 0); minWidth = 0; minimumWidth = 0; minHeight = 0; minimumHeight = 0
        contentDescription = description; setOnClickListener { action() }
    }
    private fun field(parent: ViewGroup, hint: String, value: String = "", single: Boolean = false): EditText = EditText(this).apply {
        this.hint = hint; setText(value); setTextColor(ink); setHintTextColor(muted); textSize = 16f
        setPadding(dp(12), dp(12), dp(12), dp(12)); background = shape(base, 12); setSingleLine(single)
        parent.addView(this, ViewGroup.LayoutParams(-1, -2))
    }
    private fun toggle(parent: ViewGroup, text: String, checked: Boolean = false): Switch = Switch(this).apply {
        this.text = text; textSize = 14f; setTextColor(ink); minHeight = dp(52); isChecked = checked
        setPadding(0, dp(8), 0, dp(8))
        val states = arrayOf(intArrayOf(android.R.attr.state_checked), intArrayOf())
        thumbTintList = android.content.res.ColorStateList(states, intArrayOf(accent, Color.rgb(120, 110, 150)))
        trackTintList = android.content.res.ColorStateList(states, intArrayOf(Color.rgb(96, 70, 150), Color.rgb(44, 36, 70)))
        parent.addView(this, ViewGroup.LayoutParams(-1, -2))
    }
    private fun spinner(parent: ViewGroup): Spinner = Spinner(this).apply {
        minimumHeight = dp(48); background = shape(base, 12, Color.rgb(60, 46, 94))
        setPopupBackgroundDrawable(shape(surface, 16, Color.rgb(72, 48, 109)))
        setPadding(dp(12), dp(4), dp(12), dp(4))
        parent.addView(this, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = dp(8) })
    }
    /** App-styled bottom sheet: dark rounded panel, bold title, × close. Caller shows it. */
    /**
     * A screen of its own inside this window, opened over the one before it, as in a messaging app.
     * It behaves like a Dialog (show, dismiss, isShowing, a dismiss listener), so every caller stays
     * the same; ‹ or the system back gesture returns to the screen below. Being part of the activity's
     * window, it gets the keyboard's insets, which an Android 15 dialog no longer does.
     */
    inner class Page : android.app.Dialog(this@MainActivity) {
        private var content: View? = null
        private var dismissed: android.content.DialogInterface.OnDismissListener? = null
        private var open = false
        /** What ‹ and the back gesture do; closing the page by default. */
        var onBack: () -> Unit = { dismiss() }
        override fun setContentView(view: View) { content = view }
        override fun setOnDismissListener(listener: android.content.DialogInterface.OnDismissListener?) { dismissed = listener }
        override fun isShowing() = open
        override fun show() {
            val view = content ?: return
            if (open) return
            (view.parent as? ViewGroup)?.removeView(view)
            open = true; pageStack.add(this); hideKeyboard()
            host.addView(view, FrameLayout.LayoutParams(-1, -1))
            view.requestApplyInsets()
            view.translationX = host.width.toFloat()
            view.animate().translationX(0f).setDuration(180).withEndAction { showTopPage() }.start()
        }
        override fun dismiss() {
            val view = content ?: return
            if (!open) return
            open = false; pageStack.remove(this); hideKeyboard(); showTopPage()
            view.animate().translationX(host.width.toFloat()).setDuration(160).withEndAction { host.removeView(view) }.start()
            dismissed?.onDismiss(this)
        }
    }
    private val pageStack = mutableListOf<Page>()
    private lateinit var host: FrameLayout
    /** Only the top screen is shown; the ones below wait, the home screen at the bottom. */
    private fun showTopPage() {
        if (!::host.isInitialized) return
        val top = pageStack.lastOrNull()
        for (index in 0 until host.childCount) {
            val child = host.getChildAt(index)
            child.visibility = if (top == null && index == 0 || child.tag === top) View.VISIBLE else View.INVISIBLE
        }
    }
    private fun hideKeyboard() {
        if (!::host.isInitialized) return
        (getSystemService(INPUT_METHOD_SERVICE) as android.view.inputmethod.InputMethodManager).hideSoftInputFromWindow(host.windowToken, 0)
    }
    @Deprecated("Also handles the back gesture on Android 12 and later without predictive back.")
    override fun onBackPressed() {
        val top = pageStack.lastOrNull()
        if (top != null) top.onBack() else @Suppress("DEPRECATION") super.onBackPressed()
    }
    /**
     * Full-screen pages for anything tall or with text to type (`page`), small bottom sheets for questions.
     * Both lift their content above the keyboard and the navigation bar.
     */
    private fun bottomSheet(title: String, body: View, tall: Boolean = false, page: Boolean = tall, onDismiss: () -> Unit = {}): android.app.Dialog {
        val panel = column().apply { background = if (page) android.graphics.drawable.ColorDrawable(base) else shape(base, 28) }
        val header = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(dp(if (page) 8 else 20), dp(10), dp(12), dp(4)) }
        panel.addView(header)
        val dialog = if (page) Page() else android.app.Dialog(this)
        if (page) header.addView(Button(this).apply {
            text = "‹"; textSize = 30f; contentDescription = "Back"; setTextColor(ink); background = shape(base)
            setPadding(0, 0, 0, dp(4)); minWidth = 0; minimumWidth = 0; setOnClickListener { (dialog as Page).onBack() }
        }, LinearLayout.LayoutParams(dp(48), dp(48)).apply { marginEnd = dp(4) })
        header.addView(TextView(this).apply { text = title; textSize = 20f; setTextColor(ink); typeface = Typeface.DEFAULT_BOLD
            maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END }, LinearLayout.LayoutParams(0, -2, 1f))
        if (!page) header.addView(Button(this).apply {
            text = "×"; textSize = 28f; contentDescription = "Close $title"; setTextColor(muted); background = shape(base)
            setPadding(0, 0, 0, 0); setOnClickListener { dialog.dismiss() }
        }, LinearLayout.LayoutParams(dp(48), dp(48)))
        val banner = noteBanner(panel)
        panel.addView(body, LinearLayout.LayoutParams(-1, if (tall) 0 else -2, if (tall) 1f else 0f))
        panel.tag = dialog
        dialog.setContentView(panel)
        dialog.setOnDismissListener { noteBanners.remove(banner); onDismiss() }
        // Edge to edge: the panel keeps clear of the status bar (a page), the keyboard and the navigation bar.
        val top = panel.paddingTop; val bottom = panel.paddingBottom
        panel.setOnApplyWindowInsetsListener { view, insets ->
            val ime = insets.getInsets(android.view.WindowInsets.Type.ime()).bottom
            val bars = insets.getInsets(android.view.WindowInsets.Type.systemBars())
            view.setPadding(bars.left, top + if (page) bars.top else 0, bars.right, bottom + maxOf(ime, bars.bottom))
            insets
        }
        if (page) return dialog
        dialog.window?.apply {
            setDecorFitsSystemWindows(false)
            setBackgroundDrawable(android.graphics.drawable.ColorDrawable(Color.TRANSPARENT))
            setGravity(Gravity.BOTTOM)
            setSoftInputMode(android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
            addFlags(android.view.WindowManager.LayoutParams.FLAG_DIM_BEHIND)
            attributes = attributes.apply { dimAmount = .6f }
        }
        return dialog
    }
    private fun noteBanner(parent: LinearLayout): TextView {
        val banner = TextView(this).apply {
            textSize = 13f; setTextColor(base); typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            background = shape(accent, 16); setPadding(dp(14), dp(8), dp(14), dp(8)); gravity = Gravity.CENTER
            maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END; visibility = View.GONE
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            setOnClickListener { if (noteMode) finishNote() }
        }
        parent.addView(banner, LinearLayout.LayoutParams(-1, -2).apply { setMargins(dp(12), dp(4), dp(12), dp(4)) })
        noteBanners.add(banner); updateNoteBanner()
        return banner
    }
    private fun updateNoteBanner() {
        val text = (if (notePaused) "⏸  Note paused" else "●  Recording note") + " · ${noteTitle.ifEmpty { "Untitled" }} · $noteWords words · tap to finish"
        noteBanners.forEach { banner ->
            banner.visibility = if (noteMode) View.VISIBLE else View.GONE
            banner.text = text; banner.contentDescription = "$text. Double tap to finish and save the note."
        }
    }
    /** A question Chintu is waiting on, with tappable answers; lives on the home screen and in the chat. */
    private fun questionBar(parent: LinearLayout, index: Int = -1) {
        val bar = column(padding = 12).apply { background = shape(surface, 18, accent); visibility = View.GONE }
        parent.addView(bar, index, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(6); bottomMargin = dp(6) })
        questionBars.add(bar)
    }
    private fun renderQuestion() {
        val question = resumeQuestion
        cardQuestion?.let { asked ->
            questionBars.forEach { bar ->
                bar.removeAllViews(); bar.visibility = View.VISIBLE
                label(bar, cardQuestionText, 14f, ink)
                val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.END }
                bar.addView(row, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(6) })
                listOf("No" to false, "Yes" to true).forEach { (name, yes) ->
                    row.addView(pill(name, name) { answerCardQuestion(asked, yes) }, LinearLayout.LayoutParams(-2, dp(40)).apply { marginStart = dp(6) })
                }
            }
            return
        }
        questionBars.forEach { bar ->
            bar.removeAllViews()
            bar.visibility = if (question == null) View.GONE else View.VISIBLE
            if (question == null) return@forEach
            label(bar, questionText, 14f, ink)
            val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.END }
            bar.addView(row, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(6) })
            val answers = when (question) {
                ResumeAnswer.Question.CONTINUE_OR_NEW -> listOf("Continue" to ResumeAnswer.Answer.CONTINUE, "New chat" to ResumeAnswer.Answer.NEW)
                ResumeAnswer.Question.RECAP_OR_FRESH -> listOf("Recap" to ResumeAnswer.Answer.RECAP, "Start fresh" to ResumeAnswer.Answer.FRESH)
                ResumeAnswer.Question.CHECK_INTERRUPTED -> listOf("Not yet" to ResumeAnswer.Answer.LATER, "Checked, continue" to ResumeAnswer.Answer.CONTINUE)
            }
            answers.forEach { (name, answer) ->
                row.addView(pill(name, name) { answerQuestion(answer) }, LinearLayout.LayoutParams(-2, dp(40)).apply { marginStart = dp(6) })
            }
        }
    }
    private fun showSheet(dialog: android.app.Dialog, tall: Boolean = false) {
        dialog.show()
        dialog.window?.setLayout(-1, if (tall) (resources.displayMetrics.heightPixels * .82f).toInt() else -2)
    }
    /** Replaces the stock message dialog for long status text. */
    private fun showMessage(title: String, text: CharSequence) {
        val body = column(padding = 20)
        label(body, text.toString(), 16f, ink); gap(body)
        val dialog = bottomSheet(title, body)
        button(body, "OK", true) { dialog.dismiss() }
        showSheet(dialog)
    }
    private fun buildUi(state: Bundle?) {
        val root = column(padding = 24).apply { setBackgroundColor(base) }
        root.setOnApplyWindowInsetsListener { view, insets ->
            val bars = insets.getInsets(android.view.WindowInsets.Type.systemBars() or android.view.WindowInsets.Type.ime())
            view.setPadding(dp(24) + bars.left, dp(12) + bars.top, dp(24) + bars.right, dp(12) + bars.bottom)
            insets
        }
        val header = FrameLayout(this)
        root.addView(header, LinearLayout.LayoutParams(-1, dp(52)))
        greetingLabel = TextView(this).apply {
            text = greetingText(); textSize = 15f; setTextColor(muted); gravity = Gravity.CENTER
        }
        greetingLabel.maxLines = 1; greetingLabel.ellipsize = android.text.TextUtils.TruncateAt.END
        header.addView(greetingLabel, FrameLayout.LayoutParams(-1, -1).apply { marginStart = dp(96); marginEnd = dp(96) })
        audioButton = ImageButton(this).apply {
            setImageResource(android.R.drawable.ic_lock_silent_mode_off)
            imageTintList = android.content.res.ColorStateList.valueOf(muted)
            background = shape(base, 24); setPadding(dp(12), dp(12), dp(12), dp(12))
            contentDescription = "Switch audio device"
            setOnClickListener { showAudioPicker() }
        }
        header.addView(audioButton, FrameLayout.LayoutParams(dp(48), dp(48), Gravity.START or Gravity.CENTER_VERTICAL))
        val settingsButton = Button(this).apply {
            text = "⚙"; textSize = 24f; setTextColor(muted); background = shape(base, 24)
            setPadding(0, 0, 0, 0); minWidth = 0; minimumWidth = 0
            contentDescription = "System settings"; setOnClickListener { showPage(2) }
        }
        header.addView(settingsButton, FrameLayout.LayoutParams(dp(48), dp(48), Gravity.END or Gravity.CENTER_VERTICAL))
        todayButton = Button(this).apply {
            text = "✓"; textSize = 22f; setTextColor(accent); background = shape(base, 24)
            setPadding(0, 0, 0, 0); minWidth = 0; minimumWidth = 0; visibility = View.GONE
            contentDescription = "Today: Ataria board"; setOnClickListener { showToday() }
        }
        header.addView(todayButton, FrameLayout.LayoutParams(dp(48), dp(48), Gravity.END or Gravity.CENTER_VERTICAL).apply { marginEnd = dp(48) })
        cardsButton = Button(this).apply {
            text = "📋"; textSize = 18f; setTextColor(accent); background = shape(base, 24)
            setPadding(0, 0, 0, 0); minWidth = 0; minimumWidth = 0; visibility = View.GONE
            contentDescription = "Cards: your board"; setOnClickListener { showBoard() }
        }
        header.addView(cardsButton, FrameLayout.LayoutParams(dp(48), dp(48), Gravity.START or Gravity.CENTER_VERTICAL).apply { marginStart = dp(48) })
        noteBanner(root)
        // Says what is happening (listening, working, speaking); nothing at all while idle.
        phaseLabel = label(root, "", 23f, ink, true).apply { gravity = Gravity.CENTER; maxLines = 2; minHeight = dp(76); visibility = View.GONE }
        val stage = FrameLayout(this).apply { minimumHeight = dp(160) }
        root.addView(stage, LinearLayout.LayoutParams(-1, 0, 1f))
        avatar = ChintuAvatar(this).apply { isFocusable = true; setOnClickListener { mic.performClick() } }
        stage.addView(avatar, FrameLayout.LayoutParams(-1, -1))
        // Result counter riding on the orb: appears when the daemon finished something the owner hasn't read.
        orbBadge = TextView(this).apply {
            textSize = 13f; setTextColor(base); typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            background = shape(accent, 16); setPadding(dp(12), dp(6), dp(12), dp(6)); visibility = View.GONE
            contentDescription = "New results. Open the chat"
            setOnClickListener { if (store.gateway.isNotBlank()) { activityStore().markAllSeen(); updateActivityBadge() }; showConversation() }
        }
        stage.addView(orbBadge, FrameLayout.LayoutParams(-2, -2, Gravity.TOP or Gravity.END).apply { topMargin = dp(8); marginEnd = dp(8) })
        label(root, "CHINTU", 20f, ink).apply {
            gravity = Gravity.CENTER; letterSpacing = .35f
            contentDescription = "Chintu: Conversational Hands-free Interface to Networked Terminals and Utilities"
            setOnClickListener { showMessage("CHINTU", "Conversational Hands-free Interface to Networked Terminals & Utilities.\n\nYour voice. Your computers.") }
        }
        gap(root, 18)
        status = label(root, "Tap the orb and say it. Hold the mic to type.", 14f, muted).apply {
            gravity = Gravity.CENTER; minHeight = dp(50); maxLines = 2
            ellipsize = android.text.TextUtils.TruncateAt.END
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            setOnClickListener { if (text.isNotBlank()) showMessage("Status", text) }
        }
        destinationLabel = label(root, "Choose a computer  ›", 13f, muted).apply {
            gravity = Gravity.CENTER; minHeight = dp(48); maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END
            setOnClickListener { showPage(1) }; isFocusable = true; contentDescription = "Choose execution computer"
        }
        questionBar(root)
        // Voice and chat share one conversation. Its name is kept here, but the home screen shows only the
        // 💬 button, which lists every chat like a messaging app.
        chatLabel = TextView(this).apply {
            text = "💬  New chat  ›"; textSize = 13f; setTextColor(muted); gravity = Gravity.CENTER; maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END; isFocusable = true; minHeight = dp(44)
            contentDescription = "Open the current chat"; setOnClickListener { showConversation() }
        }
        val controls = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        root.addView(controls, LinearLayout.LayoutParams(-1, dp(76)))
        val keyboard = Button(this).apply {
            text = "⌨"; textSize = 25f; contentDescription = "Type or view conversation"
            setTextColor(muted); background = shape(base, 28); setPadding(0, 0, 0, 0)
            setOnClickListener { showConversation() }
        }
        controls.addView(keyboard, LinearLayout.LayoutParams(dp(52), dp(52)))
        noteButton = Button(this).apply {
            text = "✎"; textSize = 24f; contentDescription = "Take a note"
            setTextColor(muted); background = shape(base, 28); setPadding(0, 0, 0, 0); minWidth = 0; minimumWidth = 0
            setOnClickListener { toggleNoteMode() }
            setOnLongClickListener { showNotes(); true }
        }
        controls.addView(noteButton, LinearLayout.LayoutParams(dp(52), dp(52)).apply { marginStart = dp(4) })
        mic = ImageButton(this).apply {
            setImageResource(android.R.drawable.ic_btn_speak_now)
            imageTintList = android.content.res.ColorStateList.valueOf(ink)
            scaleType = android.widget.ImageView.ScaleType.FIT_CENTER
            background = shape(surface, 36, Color.rgb(72, 48, 109)); setPadding(dp(20), dp(20), dp(20), dp(20))
            contentDescription = "Tap to speak"
            setOnClickListener {
                when {
                    noteMode && !notePaused -> { notePaused = true; updateNoteBanner(); flushNote(notePartial, final = true); speech.cancelRecognition(); muteRecognizerTones(false); setPhase(VoicePhase.IDLE); showStatus("Note paused. Tap the mic to continue, or ✎ to finish.") }
                    noteMode -> { notePaused = false; updateNoteBanner(); muteRecognizerTones(true); setPhase(VoicePhase.IDLE); showStatus("Listening again."); requestListen() }
                    speech.isSpeaking -> { speech.stopSpeaking(); scheduleListening() }
                    speech.isListening -> speech.finish()
                    else -> { reviewPending = false; autoRetries = 0; requestListen() }
                }
            }
        }
        // Side buttons sit in equal-weight slots so the round mic stays centred under the orb.
        val slot = { view: View -> FrameLayout(this).apply { addView(view, FrameLayout.LayoutParams(dp(52), dp(52), Gravity.CENTER)) } }
        controls.removeView(keyboard); controls.removeView(noteButton)
        // Typing lives behind a long-press on the mic; the home row stays note · speak · audio.
        mic.setOnLongClickListener { showConversation(); true }
        controls.addView(slot(noteButton), LinearLayout.LayoutParams(0, dp(72), 1f))
        controls.addView(mic, LinearLayout.LayoutParams(dp(72), dp(72)))
        // Chats sit beside the mic and look like it: tap for the list of chats, hold for the current one.
        val chatsButton = Button(this).apply {
            text = "💬"; textSize = 22f; setTextColor(ink); background = shape(surface, 28, Color.rgb(72, 48, 109))
            setPadding(0, 0, 0, 0); minWidth = 0; minimumWidth = 0
            contentDescription = "Chats. Hold to open the current chat"
            setOnClickListener { showChats() }
            setOnLongClickListener { showConversation(); true }
        }
        controls.addView(slot(chatsButton), LinearLayout.LayoutParams(0, dp(72), 1f))
        gap(root, 8)
        // Configuration and conversation remain detached until a sheet is requested.
        val chat = column().apply { setPadding(dp(16), 0, dp(16), dp(12)) }
        pages.add(chat)
        repeat(3) { pages.add(ScrollView(this).apply { isFillViewport = false; clipToPadding = false }) }
        val chatHeader = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        chat.addView(chatHeader, LinearLayout.LayoutParams(-1, -2))
        val titles = column()
        chatTitle = label(titles, "New chat", 17f, ink, true).apply { maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END }
        chatSubtitle = label(titles, "", 12f, muted).apply { maxLines = 2; ellipsize = android.text.TextUtils.TruncateAt.END }
        chatHeader.addView(titles, LinearLayout.LayoutParams(0, -2, 1f))
        titles.isClickable = true; titles.contentDescription = "Chat title. Tap to rename"
        titles.setOnClickListener { store.conversation?.takeIf { it.optBoolean("created") }?.let { showRenameChat(it) } }
        muteButton = pill("🔊", "Replies are read aloud. Tap to mute") { toggleChatMute() }
        chatHeader.addView(muteButton, LinearLayout.LayoutParams(-2, dp(40)).apply { marginEnd = dp(6) })
        chatHeader.addView(pill("#", "Tag this chat") { showTagChat() }, LinearLayout.LayoutParams(-2, dp(40)).apply { marginEnd = dp(6) })
        chatHeader.addView(pill("Tools", "Tools the agent can use") { showTools() }, LinearLayout.LayoutParams(-2, dp(40)))
        chatHeader.addView(pill("＋", "Start a new chat") { showNewChat() }, LinearLayout.LayoutParams(-2, dp(40)).apply { marginStart = dp(6) })
        output = label(chat, "", 13f, muted).apply { maxLines = 3; ellipsize = android.text.TextUtils.TruncateAt.END; setPadding(0, dp(6), 0, dp(6)) }
        chatScroll = ScrollView(this).apply { isFillViewport = true; clipToPadding = false }
        chatMessages = column(chatScroll)
        chat.addView(chatScroll, LinearLayout.LayoutParams(-1, 0, 1f))
        questionBar(chat)
        liveBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; visibility = View.GONE
            background = shape(surface, 18, accent); setPadding(dp(14), dp(8), dp(8), dp(8))
        }
        liveText = TextView(this).apply { textSize = 14f; setTextColor(ink); maxLines = 3; ellipsize = android.text.TextUtils.TruncateAt.START }
        liveBar.addView(liveText, LinearLayout.LayoutParams(0, -2, 1f))
        liveBar.addView(pill("Done", "Finish Live") { endLive("Finishing what you asked for.") }, LinearLayout.LayoutParams(-2, dp(40)))
        chat.addView(liveBar, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(6) })
        val composer = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.BOTTOM; setPadding(0, dp(8), 0, 0) }
        chat.addView(composer, LinearLayout.LayoutParams(-1, -2))
        transcript = field(composer, "Message", state?.getString("transcript") ?: store.draft).apply {
            minLines = 1; maxLines = 5; inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            background = shape(surface, 22); layoutParams = LinearLayout.LayoutParams(0, -2, 1f)
        }
        transcript.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) {
                if (settingTranscript || !::speech.isInitialized) return
                waitingForRoute = false; handler.removeCallbacks(routeTimeout)
                speech.cancelRecognition(); handler.removeCallbacks(listenAgain)
                reviewPending = !s.isNullOrBlank(); store.draft = s?.toString().orEmpty()
            }
        })
        composer.addView(ImageButton(this).apply {
            setImageResource(android.R.drawable.ic_btn_speak_now); imageTintList = android.content.res.ColorStateList.valueOf(ink)
            scaleType = android.widget.ImageView.ScaleType.FIT_CENTER; background = shape(surface, 24); setPadding(dp(10), dp(10), dp(10), dp(10))
            contentDescription = "Speak into this chat"
            setOnClickListener { if (speech.isListening) speech.finish() else { reviewPending = false; autoRetries = 0; requestListen() } }
        }, LinearLayout.LayoutParams(dp(48), dp(48)).apply { marginStart = dp(6) })
        liveButton = Button(this).apply {
            text = "Live"; textSize = 14f; isAllCaps = false; setTextColor(accent); background = shape(surface, 24, accent); setPadding(dp(12), 0, dp(12), 0)
            minWidth = 0; minimumWidth = 0; visibility = View.GONE; contentDescription = "Live: keep talking while the computer works"; setOnClickListener { startLive() }
        }
        composer.addView(liveButton, LinearLayout.LayoutParams(-2, dp(48)).apply { marginStart = dp(6) })
        send = Button(this).apply {
            text = "➤"; textSize = 20f; setTextColor(base); background = shape(accent, 24); setPadding(0, 0, 0, 0)
            minWidth = 0; minimumWidth = 0; contentDescription = "Send"; setOnClickListener { handleTypedSend() }
        }
        composer.addView(send, LinearLayout.LayoutParams(dp(48), dp(48)).apply { marginStart = dp(6) })
        val devices = column(pages[1], 20)
        val hosts = card(devices)
        label(hosts, "Your computers", 20f, ink, true)
        connectionLabel = label(hosts, "Pair a computer to get started.", 13f, muted)
        computerList = column(hosts); gap(hosts)
        button(hosts, "Add a computer", true) { showComputerDialog(null) }; gap(hosts, 8)
        gap(hosts, 6)
        label(hosts, "Also on your Tailscale network", 15f, ink, true)
        discoveryStatus = label(hosts, "Pair one computer and the others appear here automatically.", 13f, muted)
        discoveryList = column(hosts); gap(hosts, 4)
        button(hosts, "Refresh network") { discover() }
        val audioCard = card(devices)
        label(audioCard, "Audio", 20f, ink, true)
        audioLabel = label(audioCard, "Phone microphone and speaker", 13f, muted)
        audioList = column(audioCard); gap(audioCard, 8)
        button(audioCard, "Switch audio device") { showAudioPicker() }; gap(audioCard, 8)
        button(audioCard, "Bluetooth settings") { startActivity(Intent(Settings.ACTION_BLUETOOTH_SETTINGS)) }
        val settings = column(pages[2], 20)
        button(settings, "Computers & audio  ›") { showPage(1) }; gap(settings, 8)
        // Every result, to look back at; the current ones are read in the chat.
        activityButton = button(settings, "Activity log  ›") { showActivity() }.apply { contentDescription = "Activity log" }
        gap(settings, 16)
        val voice = card(settings)
        label(voice, "Conversation", 20f, ink, true)
        handsFree = toggle(voice, "Hands-free while the app is open")
        handsFree.setOnCheckedChangeListener { _, enabled ->
            handler.removeCallbacks(listenAgain)
            if (enabled) { reviewPending = false; scheduleListening() }
            else if (::speech.isInitialized) {
                waitingForRoute = false; handler.removeCallbacks(routeTimeout); speech.cancelRecognition()
            }
        }
        wakeWord = toggle(voice, "Wake word · say \u201cChintu\u201d any time, even with the screen off",
            preferences.getBoolean(WakeWordService.PREF_ENABLED, false))
        wakeWord.setOnCheckedChangeListener { _, enabled ->
            if (enabled) enableWakeWord()
            else { preferences.edit().putBoolean(WakeWordService.PREF_ENABLED, false).apply(); WakeWordService.stop(this) }
        }
        autoSpeech = toggle(voice, "Read replies aloud", preferences.getBoolean("auto_speech", true))
        autoSpeech.setOnCheckedChangeListener { _, _ -> updateMuteButton() }; updateMuteButton()
        autoSend = toggle(voice, "Send voice instructions automatically", preferences.getBoolean("auto_send", true))
        quiet = toggle(voice, "Quiet mode · queue silently, read results in the Activity log", preferences.getBoolean("quiet", false))
        label(voice, "Off means you review your words in the conversation sheet before each send. Hands-free stops when you leave the app.", 12f, muted)
        gap(voice)
        language = field(voice, "Speech language · en-IN", preferences.getString("language", java.util.Locale.getDefault().toLanguageTag()).orEmpty(), true)
        online = toggle(voice, "Allow online Android speech when on-device speech is unavailable", preferences.getBoolean("online", false))
        val execution = card(settings)
        label(execution, "Workspace & agent", 20f, ink, true)
        runLabel = label(execution, "Choose these once for each computer.", 13f, muted)
        label(execution, "A chat keeps the workspace, agent and permission profile it started with. Changing them here starts a new chat with your next message.", 12f, muted)
        project = spinner(execution); provider = spinner(execution); profile = spinner(execution)
        setOptions(project, listOf("Choose workspace")); setOptions(provider, listOf("Choose agent")); setOptions(profile, listOf("Choose permission profile"))
        val selection = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                if (!rebuildingSelections) { updateProfiles(); persistChoices() }
            }
            override fun onNothingSelected(parent: AdapterView<*>?) {}
        }
        project.onItemSelectedListener = selection; provider.onItemSelectedListener = selection
        profile.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) { if (!rebuildingSelections) persistChoices() }
            override fun onNothingSelected(parent: AdapterView<*>?) {}
        }
        gap(execution)
        button(execution, "Reconnect") { selectedComputer?.let { connect(it, false) } ?: showPage(1) }
        val activityPage = column(pages[3], 20)
        activityStatus = label(activityPage, "Final results from your computers. Kept for seven days on this phone.", 13f, muted); gap(activityPage, 8)
        activityList = column(activityPage); gap(activityPage, 8)
        button(activityPage, "Load older from the computer") { loadOlderActivity() }
        val notesCard = card(settings)
        label(notesCard, "Notes", 20f, ink, true)
        label(notesCard, "Tap ✎ to dictate a note into a Markdown file on the computer; hold ✎ to see your notes. Say \u201cfinish note\u201d, or just \u201cChintu\u201d, to save it.", 12f, muted)
        gap(notesCard, 8)
        button(notesCard, "Your notes and notes folder  ›") { showNotes() }
        val history = card(settings)
        label(history, "Recent tasks", 20f, ink, true)
        task = spinner(history); setOptions(task, listOf("Choose a task"))
        button(history, "Read selected task") { readTask() }; gap(history, 8)
        button(history, "Test text connection") { echo() }
        gap(settings, 8)
        label(settings, "CHINTU · Conversational Hands-free Interface to Networked Terminals & Utilities", 12f, muted).apply { gravity = Gravity.CENTER; letterSpacing = .02f }
        label(settings, "Your voice. Your computers.", 12f, muted).apply { gravity = Gravity.CENTER }
        gap(settings, 8)
        button(settings, "Open-source licences") { showLicences() }
        gap(settings, 16)
        host = FrameLayout(this).apply { setBackgroundColor(base) }
        host.addView(root, FrameLayout.LayoutParams(-1, -1))
        setContentView(host)
    }
    private fun dismissSheet() { sheet?.dismiss() }
    private fun showConversation() {
        if (chatOpen && sheet?.isShowing == true) { renderChat(); return }
        openSheet(0, selectedComputer?.let { "Chat · ${it.name}" } ?: "Chat")
        renderChat(); loadChat()
    }
    private var noteEnteredAt = 0L
    private fun toggleNoteMode() {
        // Debounce: a second tap within 1.5 s of starting is almost always an accidental double tap.
        if (noteMode) { if (System.currentTimeMillis() - noteEnteredAt < 1500) return; finishNote(); return }
        startNote(null)
    }
    private fun notesReady(): Boolean {
        if (selectedComputer == null || !store.isPaired() || !connected) { respond("Connect a computer first, then I can take notes there."); return false }
        if (busy) { showStatus("One moment, finishing the current request."); return false }
        return true
    }
    /** A new note, optionally titled; the file is written on the computer after every phrase. */
    private fun startNote(title: String?) {
        if (noteMode) { respond("A note is already open. Say finish note first."); return }
        if (!notesReady()) return
        val origin = store
        speech.pause(); handler.removeCallbacks(listenAgain)
        if (title != null && needsUpdate("Naming a note")) return
        val body = JSONObject().apply { title?.trim()?.take(120)?.takeIf { it.isNotEmpty() }?.let { put("title", it) } }
        background("Starting a note…") { ticket ->
            val created = api(origin).call("POST", "/api/v1/notes", body.toString())
            ui(ticket) {
                enterNoteMode(created.getString("note_id"), origin.gateway, created.text("title"))
                showStatus("Go ahead, I'm writing this down.")
                handler.postDelayed({ if (noteMode && foreground) requestListen() }, 300)
            }
        }
    }
    /** Continue a note where it ended; a finished one is reopened and the next words go under a "Continued" heading. */
    private fun continueNote(note: JSONObject) {
        if (noteMode) { respond("A note is already open. Say finish note first."); return }
        if (!notesReady()) return
        val origin = store; val id = note.getString("note_id")
        speech.pause(); handler.removeCallbacks(listenAgain)
        background("Opening “${note.text("title")}”…") { ticket ->
            val opened = if (note.optString("state") == "open") note else api(origin).call("POST", "/api/v1/notes/$id/reopen", "{}")
            ui(ticket) {
                overlay?.dismiss()
                enterNoteMode(id, origin.gateway, opened.text("title"), opened.optInt("words"))
                respond("Continuing ${opened.text("title")}. Go ahead.")
            }
        }
    }
    /** "Chintu, continue note [TITLE]": the title is matched like a computer name; without one, the latest note. */
    private fun continueNoteByVoice(title: String?) {
        if (!notesReady() || needsUpdate("Continuing a note")) return
        val origin = store
        background("Looking for your note…") { ticket ->
            val notes = mutableListOf<JSONObject>(); var next: String? = null
            do {
                val page = api(origin).call("GET", "/api/v1/notes?limit=100" + (next?.let { "&cursor=${enc(it)}" } ?: ""))
                val array = page.getJSONArray("notes")
                for (i in 0 until array.length()) notes.add(array.getJSONObject(i))
                next = if (page.isNull("next_cursor")) null else page.getString("next_cursor")
            } while (next != null && notes.size < 300)
            val match = if (title == null) null else DestinationMatcher.match(title, notes.filter { VoiceCommand.normalize(it.text("title")).isNotEmpty() }
                .map { DestinationMatcher.Destination(it.getString("note_id"), it.text("title"), "") })
            ui(ticket) {
                when {
                    notes.isEmpty() -> respond("You don't have any notes on ${selectedComputer?.name ?: "this computer"} yet. Say Chintu, new note.")
                    match == null -> handler.post { continueNote(notes.first()) }
                    match.status() == DestinationMatcher.Status.MATCHED ->
                        handler.post { continueNote(notes.first { it.getString("note_id") == match.destination().id() }) }
                    match.status() == DestinationMatcher.Status.AMBIGUOUS -> { respond("More than one note is called $title. Pick the one you mean."); handler.post { showNotes() } }
                    else -> { respond("I couldn't find a note called $title."); handler.post { showNotes() } }
                }
            }
        }
    }
    /** Notes on this computer: open first, then the most recent. Tap to continue, hold to move one to the Trash. */
    private fun showNotes(cursor: String? = null, earlier: List<JSONObject> = emptyList()) {
        if (!connected || !store.isPaired()) { showStatus("Connect a computer to see its notes."); return }
        if (needsUpdate("The notes list")) return
        val origin = store
        background("Loading notes…") { ticket ->
            val page = api(origin).call("GET", "/api/v1/notes?limit=50" + (cursor?.let { "&cursor=${enc(it)}" } ?: ""))
            val folder = api(origin).call("GET", "/api/v1/notes/settings")
            val array = page.getJSONArray("notes")
            val rows = earlier + (0 until array.length()).map { array.getJSONObject(it) }
            val next = if (page.isNull("next_cursor")) null else page.getString("next_cursor")
            ui(ticket) {
                val scroller = ScrollView(this); val body = column(scroller, 20)
                lateinit var dialog: android.app.Dialog
                val title = field(body, "Title (optional)", single = true)
                gap(body, 8)
                button(body, "✎  New note", true) { val name = title.text.toString(); dialog.dismiss(); startNote(name) }; gap(body)
                if (rows.isEmpty()) label(body, "No notes yet on ${selectedComputer?.name ?: "this computer"}.", 14f, muted)
                rows.forEach { note ->
                    val open = note.optString("state") == "open"
                    val row = column(padding = 14).apply { background = shape(surface, 18, if (open) accent else null); isClickable = true; isFocusable = true }
                    label(row, note.text("title"), 15f, ink, true).apply { maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END }
                    label(row, listOf(if (open) "open" else "finished", "${note.optInt("words")} words",
                        timeAgo(stamp(note.optString("updated_at")))).joinToString(" · "), 12f, muted)
                    note.text("preview").takeIf { it.isNotEmpty() }?.let { label(row, it, 13f, ink).apply { maxLines = 2; ellipsize = android.text.TextUtils.TruncateAt.END } }
                    row.contentDescription = note.text("title") + if (open) ", open note" else ""
                    row.setOnClickListener { dialog.dismiss(); continueNote(note) }
                    row.setOnLongClickListener { confirmDeleteNote(note, dialog); true }
                    body.addView(row, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = dp(8) })
                }
                if (next != null) { button(body, "Load more notes") { dialog.dismiss(); handler.post { showNotes(next, rows) } }; gap(body, 8) }
                label(body, "Tap a note to continue it. Hold a note to move its file to the computer's Trash.", 12f, muted); gap(body)
                label(body, "Notes folder", 15f, ink, true)
                label(body, folder.text("path"), 13f, muted)
                gap(body, 8)
                button(body, "Change notes folder") { showNotesFolder(folder) }
                dialog = openOverlay("Notes · ${selectedComputer?.name.orEmpty()}", scroller)
            }
        }
    }
    private fun confirmDeleteNote(note: JSONObject, list: android.app.Dialog) {
        val body = column(padding = 20)
        label(body, "Move “${note.text("title")}” to the Trash on ${selectedComputer?.name ?: "the computer"}? You can restore the file from there.", 15f); gap(body)
        val dialog = bottomSheet("Delete note", body)
        button(body, "Move to Trash", true) {
            dialog.dismiss(); list.dismiss()
            val origin = store; val id = note.getString("note_id")
            background("Deleting…") { ticket ->
                val deleted = api(origin).call("DELETE", "/api/v1/notes/$id")
                ui(ticket) {
                    if (noteId == id) exitNoteMode()
                    showStatus(if (deleted.text("trashed").isNotEmpty()) "Note moved to the Trash." else "Note deleted.")
                }
            }
        }
        gap(body, 8)
        button(body, "Keep it") { dialog.dismiss() }
        showSheet(dialog)
    }
    /** The folder notes are written to on this computer, inside the owner's home folder. */
    private fun showNotesFolder(current: JSONObject) {
        val body = column(padding = 20)
        label(body, "A folder inside ${current.text("home")} on ${selectedComputer?.name ?: "the computer"}. It's created if it doesn't exist. New notes go there; earlier notes stay where they are.", 13f, muted); gap(body)
        val home = current.text("home").trimEnd('/')
        val folder = field(body, "Notes folder, e.g. Documents/notes", current.text("path").removePrefix("$home/"), true)
        gap(body)
        val dialog = bottomSheet("Notes folder", body, page = true)
        button(body, "Save", true) {
            val value = folder.text.toString().trim().trim('/')
            if (value.isEmpty()) { showStatus("Name a folder inside your home folder."); return@button }
            dialog.dismiss()
            val origin = store
            background("Saving…") { ticket ->
                val saved = api(origin).call("POST", "/api/v1/notes/settings", JSONObject().put("folder", value).toString())
                ui(ticket) { overlay?.dismiss(); showStatus("New notes go to ${saved.text("path")}.") }
            }
        }
        showSheet(dialog)
    }
    private fun flushNote(text: String, final: Boolean) {
        val words = text.trim().split(Regex("\\s+")).filter { it.isNotBlank() }
        android.util.Log.i("Chintu", "note flush final=$final heard=${words.size} sent=$noteSentWords listening=${speech.isListening}")
        // Interval flushes keep the last word back: the recogniser is usually still finishing it.
        val upto = if (final) words.size else words.size - 1
        if (upto > noteSentWords) {
            appendNoteChunk(words.subList(noteSentWords, upto).joinToString(" "))
            noteSentWords = upto
        }
        if (final) { notePartial = ""; noteSentWords = 0 }
    }
    private fun enterNoteMode(id: String, gateway: String, title: String = "", words: Int = 0) {
        noteMode = true; noteId = id; noteWords = words; noteChunks = 0; notePartial = ""; noteSentWords = 0; noteTitle = title
        noteEnteredAt = System.currentTimeMillis(); avatar.writing = true; notePaused = false
        muteRecognizerTones(true)
        android.util.Log.i("Chintu", "note mode on: ${id.take(8)}")
        speech.onPartial = { notePartial = it }
        speech.onSessionStart = { notePartial = ""; noteSentWords = 0 }
        handler.removeCallbacks(noteFlush); handler.postDelayed(noteFlush, noteFlushInterval)
        preferences.edit().putString("open_note", id).putString("open_note_gateway", gateway).putString("open_note_title", title).apply()
        noteButton.setTextColor(accent); noteButton.background = shape(surface, 28, accent)
        updateNoteBanner(); setPhase(VoicePhase.IDLE)
    }
    private fun exitNoteMode() {
        noteMode = false; notePaused = false; noteId = null; notePartial = ""; noteSentWords = 0
        avatar.writing = false; muteRecognizerTones(false)
        speech.onPartial = null; speech.onSessionStart = null; handler.removeCallbacks(noteFlush)
        preferences.edit().remove("open_note").remove("open_note_gateway").remove("open_note_title").apply()
        noteButton.setTextColor(muted); noteButton.background = shape(base, 28)
        noteTitle = ""; updateNoteBanner(); setPhase(VoicePhase.IDLE)
    }
    /** A note left open by a restart stays open: dictation must never become an instruction. */
    private fun restoreOpenNote() {
        val id = preferences.getString("open_note", null) ?: return
        val gateway = preferences.getString("open_note_gateway", "").orEmpty()
        if (gateway != store.gateway || !store.isPaired()) return
        enterNoteMode(id, gateway, preferences.getString("open_note_title", "").orEmpty())
        showStatus("Your note is still open. Keep talking, or tap ✎ to finish it.")
        handler.postDelayed({ if (noteMode && foreground && !inDialog && !busy && !speech.isListening) requestListen() }, 1500)
    }
    private fun appendNoteChunk(text: String) {
        val id = noteId ?: return; val origin = store; val ticket = epoch
        if (text.isBlank()) return
        executor.execute {
            try {
                val progress = api(origin).call("POST", "/api/v1/notes/$id/chunks", JSONObject().put("text", text).toString())
                ui(ticket) {
                    noteWords = progress.getInt("words"); noteChunks = progress.getInt("chunks"); updateNoteBanner()
                    showStatus("Noted · $noteWords words so far. “${text.take(70)}”")
                    avatar.inkBurst()
                }
            } catch (failure: Exception) {
                ui(ticket) { showStatus("Couldn't send that part of the note; I'll keep trying with the next.") }
            }
        }
    }
    private fun finishNote() {
        val id = noteId ?: run { exitNoteMode(); return }; val origin = store
        // Flush whatever the recogniser has heard so far, including the held-back last word, before cutting it off.
        flushNote(notePartial, final = true)
        speech.cancelRecognition()
        background("Saving your note…") { ticket ->
            val saved = api(origin).call("POST", "/api/v1/notes/$id/finish", "{}")
            ui(ticket) {
                exitNoteMode()
                val words = saved.getInt("words")
                lastReply = saved.optString("text"); output.text = "Note saved as ${saved.getString("file")}\n\n${saved.optString("text")}"
                val name = saved.text("title").ifEmpty { "your note" }
                respond(if (words == 0) "That note was empty, so I didn't keep it." else "Saved $name, $words words, on ${selectedComputer?.name ?: "the computer"}.")
            }
        }
    }
    private fun updateActivityBadge() {
        if (!::activityButton.isInitialized) return
        val unseen = if (store.gateway.isBlank()) 0 else activityStore().unseen()
        activityButton.setTextColor(if (unseen > 0) accent else muted)
        activityButton.contentDescription = if (unseen > 0) "Activity log, $unseen new results" else "Activity log"
        if (::orbBadge.isInitialized) {
            orbBadge.text = if (unseen == 1) "1 new result" else "$unseen new results"
            if (unseen > 0 && orbBadge.visibility != View.VISIBLE) {
                orbBadge.alpha = 0f; orbBadge.visibility = View.VISIBLE; orbBadge.animate().alpha(1f).setDuration(250).start()
            } else if (unseen == 0) orbBadge.visibility = View.GONE
        }
    }
    private fun showActivity() {
        olderEntries.clear(); olderCursor = null; olderExhausted = false
        renderActivity(); openSheet(3, "Activity log")
        if (store.gateway.isNotBlank()) { activityStore().markAllSeen(); updateActivityBadge() }
    }
    private fun timeAgo(stamp: Long): String {
        if (stamp <= 0L) return ""
        val minutes = (System.currentTimeMillis() - stamp) / 60_000
        return when { minutes < 1 -> "just now"; minutes < 60 -> "$minutes min ago"; minutes < 1440 -> "${minutes / 60} h ago"; else -> "${minutes / 1440} d ago" }
    }
    private fun renderActivity() {
        if (!::activityList.isInitialized) return
        activityList.removeAllViews()
        val recent = if (store.gateway.isBlank()) emptyList() else activityStore().all()
        val rows = recent + olderEntries.filter { older -> recent.none { it.taskId == older.taskId } }
        activityStatus.text = when {
            store.gateway.isBlank() -> "Connect a computer to see its activity."
            rows.isEmpty() -> "Nothing yet. Results from ${selectedComputer?.name ?: "your computer"} will appear here."
            else -> "Final results only. The last seven days stay on this phone; older ones load from ${selectedComputer?.name ?: "the computer"}."
        }
        rows.forEach { entry ->
            val row = column(padding = 14).apply { background = shape(surface, 18); isClickable = true; isFocusable = true }
            val head = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            row.addView(head, LinearLayout.LayoutParams(-1, -2))
            val color = when (entry.state) { "succeeded" -> Color.rgb(140, 230, 170); "failed", "interrupted" -> Color.rgb(255, 150, 140); "cancelled" -> muted; else -> accent }
            head.addView(TextView(this).apply { text = if (entry.terminal) "●" else "◌"; textSize = 13f; setTextColor(color) }, LinearLayout.LayoutParams(dp(20), -2))
            head.addView(TextView(this).apply { text = entry.instruction.ifBlank { "(no text)" }; textSize = 15f; setTextColor(ink); maxLines = 2
                ellipsize = android.text.TextUtils.TruncateAt.END; typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL) }, LinearLayout.LayoutParams(0, -2, 1f))
            head.addView(TextView(this).apply { text = timeAgo(entry.updatedAt); textSize = 12f; setTextColor(muted) }, LinearLayout.LayoutParams(-2, -2))
            val detail = when {
                entry.terminal && entry.summary.isNotBlank() -> entry.summary
                entry.terminal -> "Finished: ${entry.state}"
                entry.state == "queued" -> "Queued, waiting its turn"
                else -> "Working on it…"
            }
            label(row, detail, 13f, if (entry.terminal) ink else muted).apply { maxLines = 4; ellipsize = android.text.TextUtils.TruncateAt.END; setPadding(dp(20), dp(4), 0, 0) }
            row.setOnClickListener { showMessage(entry.instruction.take(60), detail) }
            activityList.addView(row, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = dp(8) })
        }
    }
    /** Pages through the daemon's task history, oldest-first beyond what the phone keeps. */
    private fun loadOlderActivity() {
        if (store.gateway.isBlank() || !store.isPaired()) { showStatus("Connect a computer first."); return }
        if (olderExhausted) { showStatus("That's everything the computer has."); return }
        val origin = store; val cursorValue = olderCursor
        background("Loading older activity…") { ticket ->
            val suffix = cursorValue?.let { "&cursor=" + java.net.URLEncoder.encode(it, "UTF-8") }.orEmpty()
            val page = api(origin).call("GET", "/api/v1/tasks?limit=10$suffix"); val array = page.getJSONArray("tasks")
            val log = ActivityStore(this, origin.gateway)
            val fetched = (0 until array.length()).map { log.entryFrom(array.getJSONObject(it)) }
            val next = if (page.isNull("next_cursor")) null else page.getString("next_cursor")
            ui(ticket) {
                olderEntries.addAll(fetched.filter { f -> olderEntries.none { it.taskId == f.taskId } })
                olderCursor = next; olderExhausted = next == null
                renderActivity()
            }
        }
    }
    private fun showPage(index: Int) {
        if (index == 0) dismissSheet()
        else openSheet(index, if (index == 1) "Computers & audio" else "System settings")
        if (index == 1) autoDiscover()
    }
    private fun openSheet(index: Int, title: String) {
        dismissSheet()
        chatOpen = index == 0
        inDialog = !chatOpen; waitingForRoute = false; handler.removeCallbacks(routeTimeout); handler.removeCallbacks(listenAgain)
        if (::speech.isInitialized && !chatOpen) speech.cancelRecognition()
        val page = pages[index]
        (page.parent as? ViewGroup)?.removeView(page)
        lateinit var dialog: android.app.Dialog
        dialog = bottomSheet(title, page, tall = true) {
            if (sheet === dialog) {
                (page.parent as? ViewGroup)?.removeView(page)
                sheet = null; chatOpen = false; inDialog = audioPicker?.isShowing == true || overlay?.isShowing == true; scheduleListening()
            }
        }
        // Back from a chat goes to the list of chats, as in a messaging app; from there to the home screen.
        if (index == 0) (dialog as? Page)?.onBack = { dialog.dismiss(); if (overlay?.isShowing != true) showChats() }
        sheet = dialog
        showSheet(dialog, tall = true)
    }
    private fun setPhase(requested: VoicePhase) {
        // The wake-word listener gives the microphone to the conversation and takes it back when idle.
        WakeWordService.hold(requested == VoicePhase.LISTENING || requested == VoicePhase.SPEAKING ||
            (requested == VoicePhase.THINKING && ::speech.isInitialized && speech.isListening) || (noteMode && !notePaused))
        if (!::avatar.isInitialized || isDestroyed) return
        val phase = if (requested == VoicePhase.IDLE && working) VoicePhase.THINKING else requested
        // Keep the screen on through a spoken turn (it matters over the lock screen, whose timeout is short).
        if (phase == VoicePhase.IDLE) window.clearFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        avatar.phase = phase
        phaseLabel.alpha = 1f
        phaseLabel.text = when (phase) {
            VoicePhase.IDLE -> ""; VoicePhase.LISTENING -> "I'm listening…"
            VoicePhase.THINKING -> if (working) "${selectedComputer?.name ?: "Your computer"} is working on it…" else "One moment…"
            VoicePhase.SPEAKING -> "Here's what I found"
        }
        // The round button shows one of three states: speak (mic), listening (pause = finish), speaking (stop).
        // In note mode it is steady: "recording" (pause glyph) or "paused" (mic glyph), never the per-phrase churn.
        val speaking = phase == VoicePhase.SPEAKING
        val listening = if (noteMode && !speaking) !notePaused else phase == VoicePhase.LISTENING
        mic.setImageResource(when { listening -> android.R.drawable.ic_media_pause; speaking -> android.R.drawable.ic_lock_silent_mode; else -> android.R.drawable.ic_btn_speak_now })
        mic.imageTintList = android.content.res.ColorStateList.valueOf(if (listening || speaking) base else ink)
        mic.background = when {
            listening -> shape(accent, 36)
            speaking -> shape(Color.rgb(226, 190, 255), 36)
            noteMode -> shape(surface, 36, accent)
            else -> shape(surface, 36, Color.rgb(72, 48, 109))
        }
        mic.contentDescription = when {
            noteMode && !notePaused -> "Recording your note. Tap to pause."
            noteMode -> "Note paused. Tap to continue."
            listening -> "Finish speaking"; speaking -> "Stop speaking"; else -> "Tap to speak"
        }
        if (noteMode && phase != VoicePhase.SPEAKING) phaseLabel.text = "Taking a note · tap ✎ when you're done"
        phaseLabel.visibility = if (phaseLabel.text.isEmpty()) View.GONE else View.VISIBLE
    }
    private fun greetingWord(): String = when (java.util.Calendar.getInstance().get(java.util.Calendar.HOUR_OF_DAY)) {
        in 5..11 -> "Good morning"; in 12..16 -> "Good afternoon"; in 17..21 -> "Good evening"; else -> "Still up?"
    }
    private fun greetingText(): String = greetingWord() + (city?.let { "  ·  $it" } ?: "")
    private fun spokenGreeting(): String {
        val place = city?.let { " from $it" } ?: ""
        val computer = when {
            selectedComputer == null -> "No computer is paired yet. Scan a QR code when you're ready."
            connected -> "${selectedComputer!!.name} is online" + (store.choice("profile").takeIf { it == "desktop" || it == "develop" }?.let { " in $it mode" } ?: "") + "."
            else -> "${selectedComputer!!.name} is saved. I'll connect when you speak."
        }
        return "${greetingWord()}$place. $computer Try saying: ${suggestions[suggestionIndex]}."
    }
    /** Coarse location only, for a human greeting; never sent anywhere. */
    private fun fetchCity() {
        if (checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) != PackageManager.PERMISSION_GRANTED) return
        val manager = getSystemService(android.location.LocationManager::class.java) ?: return
        val providers = listOf(android.location.LocationManager.NETWORK_PROVIDER, android.location.LocationManager.PASSIVE_PROVIDER, android.location.LocationManager.GPS_PROVIDER)
        val last = providers.mapNotNull { try { if (manager.isProviderEnabled(it)) manager.getLastKnownLocation(it) else null } catch (_: Exception) { null } }
            .maxByOrNull { it.time }
        if (last != null) geocode(last)
        else try {
            manager.getCurrentLocation(android.location.LocationManager.NETWORK_PROVIDER, null, mainExecutor) { fix -> fix?.let(::geocode) }
        } catch (_: Exception) { }
    }
    private fun geocode(fix: android.location.Location) {
        executor.execute {
            val name = try {
                @Suppress("DEPRECATION")
                android.location.Geocoder(this, java.util.Locale.getDefault()).getFromLocation(fix.latitude, fix.longitude, 1)
                    ?.firstOrNull()?.let { it.locality ?: it.subAdminArea ?: it.adminArea }
            } catch (_: Exception) { null }
            handler.post { if (!isDestroyed && !name.isNullOrBlank()) { city = name; greetingLabel.text = greetingText() } }
        }
    }
    private fun showStatus(text: String) { if (!isDestroyed && ::status.isInitialized) status.text = text }
    private fun scheduleListening(delay: Long = 700) {
        handler.removeCallbacks(listenAgain)
        val reply = pendingReply
        if (reply != null && foreground && !inDialog && !busy && !speech.isListening && !speech.isSpeaking) {
            pendingReply = null
            if (liveWords == null && repliesAllowed() && selectedTask()?.optString("task_id") == reply.first) {
                speak(reply.second); return
            }
        }
        if (foreground && handsFree.isChecked) handler.postDelayed(listenAgain, delay)
    }
    private fun requestListen() {
        android.util.Log.i("Chintu", "listen requested: note=$noteMode listening=${speech.isListening} busy=$busy dialog=$inDialog")
        if (!foreground || inDialog) return
        // One attempt at a time: every restart path funnels through here, so rate-limit them together.
        val now = System.currentTimeMillis()
        if (speech.isListening || now - lastListenAttempt < 1200) return
        lastListenAttempt = now
        if (busy) { showStatus("One moment while I finish connecting."); scheduleListening(); return }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1); return
        }
        val tag = language.text.toString().trim()
        if (tag.isBlank()) { showStatus("Choose a speech language in Settings."); handsFree.isChecked = false; return }
        audio.resume()
        if (!audio.routeReady()) {
            waitingForRoute = true; handler.removeCallbacks(routeTimeout); handler.postDelayed(routeTimeout, 5000)
            showStatus("Waiting for the audio device to connect…"); return
        }
        waitingForRoute = false; handler.removeCallbacks(routeTimeout)
        speech.listen(online.isChecked, tag, dictation = noteMode && !notePaused)
    }
    /** The recogniser's start/stop tones play on the media/system streams; silence them while a note records. */
    private var tonesMuted = false
    private fun muteRecognizerTones(mute: Boolean) {
        if (mute == tonesMuted) return
        val manager = getSystemService(android.media.AudioManager::class.java) ?: return
        val action = if (mute) android.media.AudioManager.ADJUST_MUTE else android.media.AudioManager.ADJUST_UNMUTE
        for (stream in listOf(android.media.AudioManager.STREAM_MUSIC, android.media.AudioManager.STREAM_SYSTEM, android.media.AudioManager.STREAM_NOTIFICATION)) {
            try { manager.adjustStreamVolume(stream, action, 0) } catch (_: Exception) { }
        }
        tonesMuted = mute
    }
    private fun requestBluetooth() {
        if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED)
            requestPermissions(arrayOf(Manifest.permission.BLUETOOTH_CONNECT), 2)
        else { audio.resume(); audioChanged() }
    }
    private fun showAudioPicker() {
        if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
            openAudioAfterPermission = true; requestBluetooth(); return
        }
        openAudioPicker()
    }
    private fun openAudioPicker() {
        audioPicker?.dismiss()
        inDialog = true; waitingForRoute = false; handler.removeCallbacks(routeTimeout); handler.removeCallbacks(listenAgain)
        speech.cancelRecognition()
        val body = column()
        label(body, "Only devices with both a microphone and a speaker are listed.", 13f, muted).setPadding(dp(20), 0, dp(20), dp(8))
        val list = column(body, 12)
        lateinit var dialog: android.app.Dialog
        dialog = bottomSheet("Audio device", body) {
            if (audioPicker === dialog) { audioPicker = null; audioPickerRefresh = null }
            inDialog = sheet?.isShowing == true && !chatOpen; scheduleListening()
        }
        fun updateList() {
            list.removeAllViews()
            val routes = audio.routes()
            if (routes.isEmpty()) label(list, "No voice device available. Connect a headset or allow Nearby devices.", 14f, muted)
            routes.forEach { route ->
                val row = LinearLayout(this).apply {
                    orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                    setPadding(dp(18), dp(14), dp(18), dp(14))
                    background = shape(surface, 18, if (route.selected) accent else null)
                    isClickable = true; isFocusable = true
                    contentDescription = route.label + if (route.selected) ", selected" else ""
                    setOnClickListener { speech.pause(); audio.select(route.id); dialog.dismiss() }
                }
                row.addView(TextView(this).apply {
                    text = if (route.bluetooth) "ᛒ" else "☏"; textSize = 20f; gravity = Gravity.CENTER
                    setTextColor(if (route.selected) accent else muted)
                }, LinearLayout.LayoutParams(dp(32), -2).apply { marginEnd = dp(12) })
                val labels = column().apply {
                    label(this, route.label, 16f, ink, route.selected)
                    label(this, route.detail, 12f, if (route.selected) accent else muted)
                }
                row.addView(labels, LinearLayout.LayoutParams(0, -2, 1f))
                row.addView(TextView(this).apply {
                    text = if (route.selected) "●" else "○"; textSize = 18f; setTextColor(if (route.selected) accent else muted)
                }, LinearLayout.LayoutParams(-2, -2))
                list.addView(row, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = dp(8) })
            }
            gap(list, 4)
            button(list, "Bluetooth settings") { startActivity(Intent(Settings.ACTION_BLUETOOTH_SETTINGS)) }
        }
        audioPicker = dialog
        audioPickerRefresh = ::updateList
        showSheet(dialog); updateList()
    }
    private var audioPickerRefresh: (() -> Unit)? = null
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent); setIntent(intent)
        if (handleWakeIntent(intent) && foreground) { wakeLaunch = false; onWakeWord() }
        if (intent.action == Decisions.ACTION_OPEN_BOARD) {
            val from = computers.all().firstOrNull { it.url == intent.getStringExtra("gateway") }
            when {
                // The decision came from another computer: switch to it, then show its board.
                from != null && from.url != selectedComputer?.url && !busy -> { openBoardOnConnect = true; connect(from, false) }
                connected && boardEnabled && !busy -> showBoard()
                else -> openBoardOnConnect = true
            }
        }
    }
    /** The wake-word service opened the app: show it over the lock screen and listen once visible. */
    private fun handleWakeIntent(intent: Intent?): Boolean {
        if (intent?.action != WakeWordService.ACTION_WAKE) return false
        wakeLaunch = true; setShowWhenLocked(true); setTurnScreenOn(true)
        return true
    }
    private fun onWakeWord(attempt: Int = 0) {
        if (!foreground) return
        speech.stopSpeaking(); lastListenAttempt = 0L
        if (noteMode) { showStatus("Your note is open. Say finish note, or tap the banner, to save it."); WakeWordService.hold(false); return }
        // Opening the app from the background reconnects to the computer first; listen as soon as that is done
        // instead of relying on the hands-free retry, which only runs while hands-free is on.
        if (busy && attempt < 20) { showStatus("One moment, connecting…"); handler.postDelayed({ onWakeWord(attempt + 1) }, 400); return }
        if (maybeAskOnOpen(spoken = true)) return
        requestListen()
        // If listening could not start (dialog open, no permission), give the microphone back.
        handler.postDelayed({ if (!speech.isListening && !speech.isSpeaking) WakeWordService.hold(false) }, 4000)
    }
    private fun enableWakeWord() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 4); return
        }
        if (android.os.Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 5)
        preferences.edit().putBoolean(WakeWordService.PREF_ENABLED, true).apply()
        WakeWordService.start(this)
        showStatus("Say \u201cChintu\u201d, wait for the chime, then speak.")
        // Stay alive in the background, and allow opening over the lock screen when the wake word is heard.
        val power = getSystemService(android.os.PowerManager::class.java)
        if (power != null && !power.isIgnoringBatteryOptimizations(packageName)) {
            try { startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, android.net.Uri.parse("package:$packageName"))) }
            catch (_: Exception) { }
        }
        if (!Settings.canDrawOverlays(this)) {
            showStatus("Allow \u201cDisplay over other apps\u201d so \u201cChintu\u201d can open the app from the background.")
            try { startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, android.net.Uri.parse("package:$packageName"))) }
            catch (_: Exception) { }
        }
    }
    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(code, permissions, results)
        if (!foreground) return
        if (code == 1) {
            if (results.firstOrNull() == PackageManager.PERMISSION_GRANTED) requestListen()
            else { handsFree.isChecked = false; showStatus("You can type instructions while microphone access is off.") }
        } else if (code == 2) {
            audio.resume(); audioChanged()
            if (openAudioAfterPermission) { openAudioAfterPermission = false; openAudioPicker() }
        } else if (code == 3) {
            if (results.firstOrNull() == PackageManager.PERMISSION_GRANTED) fetchCity()
        } else if (code == 4) {
            if (results.firstOrNull() == PackageManager.PERMISSION_GRANTED) enableWakeWord()
            else { wakeWord.isChecked = false; showStatus("The wake word needs microphone access.") }
        }
    }
    private fun audioChanged() {
        if (!::audio.isInitialized || isDestroyed) return
        val current = audio.currentRouteLabel()
        val activeId = audio.routes().firstOrNull { it.selected }?.id
        if (activeId != lastAudioId && ::speech.isInitialized && speech.isListening) {
            speech.cancelRecognition(); showStatus("Audio changed to $current. Please repeat your instruction."); scheduleListening(1000)
        }
        lastAudioId = activeId
        if (waitingForRoute && foreground && audio.routeReady()) {
            waitingForRoute = false; handler.removeCallbacks(routeTimeout)
            handler.post { if (foreground && !inDialog && !busy && !speech.isListening && !speech.isSpeaking) requestListen() }
        }
        audioLabel.text = current
        audioButton.setImageResource(if (audio.isBluetoothActive()) android.R.drawable.stat_sys_data_bluetooth else android.R.drawable.ic_lock_silent_mode_off)
        audioButton.contentDescription = "Audio: $current. Switch device"
        audioButton.imageTintList = android.content.res.ColorStateList.valueOf(if (audio.isBluetoothActive()) accent else muted)
        audioPickerRefresh?.invoke()
        audioList.removeAllViews()
        audio.routes().forEach { route ->
            gap(audioList, 8)
            val row = button(audioList, (if (route.selected) "✓  " else "") + route.label, route.selected) {
                speech.pause()
                if (audio.select(route.id)) showStatus("Switching audio to ${route.label}…")
                scheduleListening(1200)
            }
            row.isEnabled = route.selectable; row.alpha = if (route.selectable) 1f else .55f
            label(audioList, route.detail, 12f, muted)
        }
        if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED)
            label(audioList, "Tap the audio button and allow Nearby devices to use Bluetooth.", 12f, muted)
    }
    private fun updateLive() {
        if (!::liveButton.isInitialized) return
        val on = liveWords != null
        liveButton.visibility = if (liveEnabled && connected && !on && selection()?.third == "screen") View.VISIBLE else View.GONE
        liveBar.visibility = if (on) View.VISIBLE else View.GONE
    }
    /** One task that stays open: the phone turns speech into text and sends the words as they grow, until Done. */
    private fun startLive() {
        if (liveWords != null) return
        if (noteMode) { showStatus("Finish your note first."); return }
        if (working) { showStatus("Wait for the current request, or stop it first."); return }
        val choice = selection() ?: return
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1); return
        }
        val origin = store
        speech.pause(); handler.removeCallbacks(listenAgain); dropQuestion()
        background("Starting Live…") { ticket ->
            val chat = ensureConversation(origin, choice)
            val accepted = api(origin).call("POST", "/api/v1/tasks", JSONObject().put("submission_key", java.util.UUID.randomUUID().toString())
                .put("project_id", choice.first).put("provider", choice.second).put("execution_profile", choice.third).put("instruction", "Live")
                .put("conversation_id", chat.getString("conversation_id")).put("live", true).toString()).getJSONObject("task")
            ui(ticket) {
                liveTask = accepted.getString("task_id"); liveWords = LiveOutbox()
                replaceTasks(listOf(accepted) + tasks.filter { it.getString("task_id") != accepted.getString("task_id") })
                task.setSelection(1); showTask(accepted)
                if (chatTurns.any { it.text("conversation_id") != accepted.text("conversation_id") }) { chatTurns.clear(); chatEvents.clear(); chatExpanded.clear() }
                chatTurns.add(accepted); activityStore().record(accepted); renderChat()
                liveText.text = "● Live. Say what to do and keep talking. Say “stop” to halt."
                speech.onLive = ::heardLive; muteRecognizerTones(true)
                polling = true; handler.removeCallbacks(poll); if (foreground) handler.post(poll)
                lastListenAttempt = 0L; handler.postDelayed({ if (liveWords != null) requestListen() }, 100)
            }
        }
    }
    private fun heardLive(text: String, final: Boolean) {
        val outbox = liveWords ?: return
        liveText.text = "● $text"
        outbox.heard(text, final); sendLive()
    }
    private fun sendLive(failures: Int = 0) {
        val outbox = liveWords ?: return
        sendLive(outbox, liveTask ?: return, store, epoch, failures)
    }
    /** Keeps going after Done until the last words have arrived. */
    private fun sendLive(outbox: LiveOutbox, id: String, origin: ClientStore, ticket: Int, failures: Int) {
        val message = outbox.take() ?: return
        liveSender.execute {
            try {
                api(origin).call("POST", "/api/v1/tasks/$id/words", JSONObject().put("utterance", message.utterance()).put("seq", message.seq())
                    .put("text", message.text()).put("final", message.isFinal()).put("end", message.end()).toString())
                outbox.sent(message)
                handler.post { sendLive(outbox, id, origin, ticket, 0) }
            } catch (failure: Exception) {
                outbox.failed()
                val over = failure is ApiFailure && failure.status < 500 && failure.status != 429
                ui(ticket) {
                    if (over || failures >= 8) { if (liveWords === outbox) closeLive(if (over) "Live ended." else "The connection was lost, so Live ended.") }
                    else handler.postDelayed({ sendLive(outbox, id, origin, ticket, failures + 1) }, 250L * (failures + 1))
                }
            }
        }
    }
    private fun endLive(message: String) {
        val outbox = liveWords ?: return; val id = liveTask ?: return
        outbox.end(); sendLive(outbox, id, store, epoch, 0); closeLive(message)
    }
    private fun closeLive(message: String) {
        liveWords = null; liveTask = null; speech.onLive = null
        speech.cancelRecognition(); muteRecognizerTones(false); updateLive(); showStatus(message)
    }
    private fun onUtterance(text: String) {
        autoRetries = 0
        if (liveWords != null) {   // Android 12: one utterance per session, so listen again at once
            heardLive(text, true); lastListenAttempt = 0L; handler.postDelayed({ if (liveWords != null && foreground) requestListen() }, 150); return
        }
        if (noteMode) {
            // "finish note" or the name alone ends dictation; the words said before it still belong to the note.
            val ending = VoiceCommand.noteEnding(text)
            if (ending != null) { flushNote(ending, final = true); finishNote(); return }
            flushNote(text, final = true); handler.postDelayed({ if (noteMode && !notePaused && foreground && !inDialog && !speech.isListening) requestListen() }, 400); return
        }
        lastVoiceAt = System.currentTimeMillis()
        val command = VoiceCommand.parse(text)
        cardQuestion?.let { question ->
            when (CardPhrase.answer(text)) {
                CardPhrase.Answer.YES -> { answerCardQuestion(question, true); scheduleListening(); return }
                CardPhrase.Answer.NO -> { answerCardQuestion(question, false); scheduleListening(); return }
                CardPhrase.Answer.OTHER -> dropCardQuestion(spoken = false)
            }
        }
        val cardPhrase = if (boardEnabled && connected) CardPhrase.parse(text) else null
        resumeQuestion?.let { question ->
            val answer = ResumeAnswer.parse(question, text)
            when {
                answer != ResumeAnswer.Answer.OTHER -> { answerQuestion(answer); return }
                command.kind() != VoiceCommand.Kind.TASK || cardPhrase != null -> dropQuestion()
                heldInstruction == null -> { gapConfirmedFor = store.conversation?.optString("conversation_id"); dropQuestion() }
                else -> {
                    respond(when (question) {
                        ResumeAnswer.Question.RECAP_OR_FRESH -> "Say recap, or start fresh."
                        ResumeAnswer.Question.CHECK_INTERRUPTED -> "Say checked, or not yet."
                        ResumeAnswer.Question.CONTINUE_OR_NEW -> "Say continue, or new chat."
                    })
                    return
                }
            }
        }
        if (cardPhrase != null) { askCard(CardQuestion.Phrase(cardPhrase), cardPhrase.readBack()); scheduleListening(); return }
        android.util.Log.i("Chintu", "utterance: kind=${command.kind()} words=${text.trim().split(Regex("\\s+")).size} " +
            "pending=${guard.pending() != null} computer=${selectedComputer != null} connected=$connected autoSend=${autoSend.isChecked}")
        when (command.kind()) {
            VoiceCommand.Kind.SWITCH_DESTINATION -> switchByName(command.destinationName())
            VoiceCommand.Kind.NEW_CONVERSATION -> startChatByVoice(command.folderName(), command.modelFamily())
            VoiceCommand.Kind.TAG_CONVERSATION -> tagChat(command.destinationName())
            VoiceCommand.Kind.NEW_NOTE -> startNote(command.destinationName())
            VoiceCommand.Kind.CONTINUE_NOTE -> continueNoteByVoice(command.destinationName())
            VoiceCommand.Kind.FINISH_NOTE -> respond("No note is open. Say Chintu, new note, to start one.")
            VoiceCommand.Kind.APP_ACTION -> performAppAction(command.appAction())
            VoiceCommand.Kind.UNKNOWN_COMMAND -> respond("Try “Chintu, new chat”, “Chintu, new note”, or “Chintu, switch to” followed by a saved computer name.")
            VoiceCommand.Kind.TASK -> {
                if (guard.pending() != null) {
                    reviewPending = true
                    respond("This computer has an instruction waiting for a receipt. Tap Retry, or ask me to switch computers first.")
                    return
                }
                setTranscript(text); store.draft = text
                if (selectedComputer == null) {
                    // Keep the conversation alive: say what was heard and what is needed, instead of a silent sheet.
                    reviewPending = true
                    val only = computers.all().singleOrNull()
                    if (only != null) connect(only, true) else respond(sleepingLine())
                    return
                }
                if (!connected && !ClientStore(this, selectedComputer!!.url).isPaired()) {
                    reviewPending = true; connect(selectedComputer!!, true); return
                }
                if (autoSend.isChecked) submit() else {
                    reviewPending = true; showStatus("Ready to send${selectedComputer?.let { " to ${it.name}" }.orEmpty()}."); showConversation()
                }
            }
        }
        scheduleListening()
    }
    private fun ask(question: ResumeAnswer.Question, text: String, held: String?, spoken: Boolean = true) {
        resumeQuestion = question; questionText = text; heldInstruction = held
        renderQuestion()
        if (spoken) respond(text) else showStatus(text)
    }
    /** The question lapses; held words go back to the draft so nothing the owner said is lost. */
    private fun dropQuestion() {
        heldInstruction?.let { if (transcript.text.isBlank()) { setTranscript(it); store.draft = it; reviewPending = true } }
        resumeQuestion = null; heldInstruction = null; renderQuestion()
    }
    private fun answerQuestion(answer: ResumeAnswer.Answer) {
        if (resumeQuestion == ResumeAnswer.Question.CHECK_INTERRUPTED) {
            if (answer != ResumeAnswer.Answer.CONTINUE) { dropQuestion(); respond("Your message is kept. Send it again once you've checked."); return }
            if (busy) { showStatus("Wait for the current request to finish."); return }
            val held = heldInstruction.orEmpty()
            resumeQuestion = null; heldInstruction = null; renderQuestion()
            setTranscript(held); store.draft = held; submit(heldRestart, interruptedTasks)
            return
        }
        val held = heldInstruction
        resumeQuestion = null; heldInstruction = null; renderQuestion()
        val chat = store.conversation
        fun send(restart: String?) {
            if (held == null) return
            setTranscript(held); store.draft = held; submit(restart)
        }
        when (answer) {
            ResumeAnswer.Answer.CONTINUE -> {
                gapConfirmedFor = chat?.optString("conversation_id")
                if (held != null) send(null) else respond("Carrying on with ${chat?.text("title")?.ifEmpty { null } ?: "this chat"}.")
            }
            ResumeAnswer.Answer.NEW -> {
                val choice = selection() ?: run { showStatus("Choose a workspace, agent and permission profile first."); return }
                val keep = chat?.takeIf { it.optString("project_id") == choice.first }?.text("working_directory").orEmpty()
                if (held == null) startChat(choice, keep, announce = true)
                else { store.conversation = freshChat(choice, keep); chatTurns.clear(); chatEvents.clear(); chatExpanded.clear(); renderChat(); send(null) }
            }
            ResumeAnswer.Answer.RECAP -> send("recap")
            ResumeAnswer.Answer.FRESH -> send("fresh")
            ResumeAnswer.Answer.LATER, ResumeAnswer.Answer.OTHER -> Unit
        }
    }
    /** After ten quiet minutes, opening Chintu asks whether to continue the current chat or start a new one. */
    private fun maybeAskOnOpen(spoken: Boolean): Boolean {
        val chat = store.conversation?.takeIf { it.optBoolean("created") } ?: return false
        if (resumeQuestion != null || noteMode || !connected) return false
        if (!ConversationPolicy.askOnOpen(chat.optString("conversation_id"), activeAt(chat), System.currentTimeMillis(), askedOnOpen)) return false
        askedOnOpen = true
        ask(ResumeAnswer.Question.CONTINUE_OR_NEW, "Continue ${chat.text("title").ifEmpty { "your last chat" }}, or start a new chat?", null, spoken)
        return true
    }
    private fun sessionLine(reason: String) = when (reason) {
        "interrupted" -> "The last reply was interrupted, so the agent's session may be incomplete."
        "session_missing" -> "The agent's saved session is no longer on the computer."
        else -> "This chat has no agent session to resume."
    } + " Shall I start a new session with a recap of this chat, or start fresh?"
    private fun handleTypedSend() {
        val text = transcript.text.toString().trim()
        if (text.isEmpty() && guard.pending() == null) { showStatus("Speak or type an instruction first."); return }
        if (guard.pending() != null) { submit(); return }
        val parsed = VoiceCommand.parse(text)
        val card = boardEnabled && connected && CardPhrase.parse(text) != null
        if (card || (cardQuestion != null && CardPhrase.answer(text) != CardPhrase.Answer.OTHER)) { setTranscript(""); store.draft = ""; onUtterance(text) }
        else if (parsed.kind() == VoiceCommand.Kind.TASK) submit()
        else onUtterance(text)
    }
    private fun setTranscript(text: String) {
        settingTranscript = true
        try { transcript.setText(text) } finally { settingTranscript = false }
    }
    private fun switchByName(name: String) {
        val list = computers.all().map { DestinationMatcher.Destination(it.url, it.name, it.aliases) }
        val match = DestinationMatcher.match(name, list)
        when (match.status()) {
            DestinationMatcher.Status.MATCHED -> computers.all().firstOrNull { it.url == match.destination().id() }?.let { connect(it, true) }
            DestinationMatcher.Status.AMBIGUOUS -> respond("More than one computer has that name. Choose one using the computer selector, or give it a unique alias.")
            DestinationMatcher.Status.NOT_FOUND -> respond("I don't have a computer named $name yet. Add it using the computer selector first.")
        }
    }
    /** Spoken when an instruction arrives but no computer is paired. Rotates so repeats stay fresh. */
    private val sleepingLines = listOf(
        "Sorry, Chintu is sleeping. None of your computers are plugged into my brain yet. Connect one and wake me up.",
        "I heard you, but I'm a ghost without a machine. Pair a computer and I'll get to work.",
        "Chintu is napping. No computer is connected, so there's nowhere to send that. Add one from the computer selector.",
        "That sounded important, but I'm not connected to any computer right now. Say Chintu, connect me to, and a saved computer name.",
        "All dressed up and no computer to go to. Pair one and I'll stop sulking.",
        "I'd love to help, but my hands are on another machine, and that machine isn't connected yet.",
        "Chintu is offline duty. Connect a computer through Tailscale and I'll spring back to life.",
        "Message received, destination missing. I'm a courier with no address. Add a computer first.",
        "I'm here, but your computers are not. Wake one up and say Chintu, connect me to it.",
        "No computer, no magic. Pair your Mac or your Ubuntu box and try that again.",
    )
    private fun sleepingLine(): String = sleepingLines.random()
    private fun respond(text: String) { output.text = text; lastReply = text; showStatus(text); if (!::quiet.isInitialized || speakingAllowed()) speak(text) }
    private fun speak(text: String) {
        if (text.isBlank()) { showStatus("There's nothing to read yet."); return }
        handler.removeCallbacks(listenAgain)
        if (foreground && !speech.speak(text, language.text.toString())) scheduleListening()
    }
    private fun updateDestination() {
        val saved = computers.all().size
        destinationLabel.text = when {
            selectedComputer != null -> (if (connected) "●  " else "○  ") + selectedComputer!!.name +
                (if (saved > 1) "  ·  1 of $saved computers" else "") + "  ›"
            saved > 0 -> "Choose a computer  ·  $saved saved  ›"
            else -> "Add a computer  ›"
        }
        destinationLabel.setTextColor(if (connected) accent else muted)
        connectionLabel.text = if (connected) "Connected · all new instructions go here" else if (selectedComputer != null) "Saved · reconnect to verify availability" else "Tap to connect through Tailscale"
        connectionLabel.setTextColor(if (connected) accent else muted)
        val pending = guard.pending() != null
        send.text = if (pending) "↻" else "➤"
        send.contentDescription = if (pending) "Retry on ${selectedComputer?.name ?: "computer"}" else "Send${selectedComputer?.let { " to ${it.name}" }.orEmpty()}"
        updateChatHeader()
    }
    private fun renderComputers() {
        computerList.removeAllViews()
        computers.all().forEach { computer ->
            gap(computerList)
            button(computerList, (if (computer.url == selectedComputer?.url) "✓  " else "") + computer.name,
                computer.url == selectedComputer?.url) { connect(computer, true) }
            label(computerList, java.net.URI(computer.url).host, 12f, muted)
            label(computerList, "Edit name, voice aliases & pairing", 13f, accent).apply {
                minHeight = dp(48); gravity = Gravity.CENTER_VERTICAL; setOnClickListener { showComputerDialog(computer) }
            }
        }
    }
    private fun showComputerDialog(existing: Computer?, discoveredUrl: String = "", discoveredName: String = "") {
        if (busy) { showStatus("Wait for the current request before editing a computer."); return }
        inDialog = true; waitingForRoute = false; handler.removeCallbacks(routeTimeout)
        speech.pause(); handler.removeCallbacks(listenAgain)
        val body = column(padding = 20)
        label(body, "A name you can say", 13f, muted)
        val name = field(body, "My computer", existing?.name ?: discoveredName, true); gap(body)
        val aliases = field(body, "Voice aliases, separated by commas", existing?.aliases.orEmpty(), true); gap(body)
        val url = field(body, "https://computer.tailnet.ts.net", existing?.url ?: discoveredUrl, true).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            if (existing != null) isEnabled = false
        }; gap(body)
        val secret = field(body, "Enrollment secret (first pairing)", single = true).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            typeface = Typeface.DEFAULT
        }
        label(body, "Run Chintu on this computer and use its enrollment secret. Saved paired computers don't need a new secret.", 12f, muted)
        val error = label(body, "", 13f, Color.rgb(255, 179, 157)); gap(body)
        if (existing == null || !ClientStore(this, existing.url).isPaired()) {
            button(body, "Scan the QR code shown by the computer") {
                scanPairingCode({ code ->
                    if (existing == null) { name.setText(code.name); url.setText(code.url) }
                    else if (code.url != existing.url) { error.text = "That code belongs to a different computer (${java.net.URI(code.url).host})."; return@scanPairingCode }
                    secret.setText(code.secret)
                    if (aliases.text.isBlank()) aliases.setText(code.aliases)
                    error.text = ""
                }, { message -> error.text = message })
            }
            gap(body)
        }
        val actions = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        body.addView(actions, LinearLayout.LayoutParams(-1, -2))
        val scroller = ScrollView(this).apply { isFillViewport = false; addView(body) }
        val dialog = bottomSheet(if (existing == null) "Add a computer" else existing.name, scroller, page = true) {
            inDialog = sheet?.isShowing == true && !chatOpen; scheduleListening()
        }
        if (existing != null) {
            gap(body, 14)
            val remove = button(body, "Remove this computer") { confirmRemoval(existing, dialog) }
            remove.setTextColor(Color.rgb(255, 179, 157)); gap(body, 8)
        }
        val cancel = button(actions, "Cancel") { dialog.dismiss() }
        (cancel.layoutParams as? LinearLayout.LayoutParams ?: LinearLayout.LayoutParams(0, -2, 1f)).let {
            cancel.layoutParams = LinearLayout.LayoutParams(0, -2, 1f).apply { marginEnd = dp(8) }
        }
        val save = button(actions, "Save & connect", true) {}
        save.layoutParams = LinearLayout.LayoutParams(0, -2, 1f)
        run {
            save.setOnClickListener {
                try {
                    val target = Computer(GatewayApi.validateBase(url.text.toString()), name.text.toString().trim(), aliases.text.toString().trim())
                    val enrollment = secret.text.toString().trim()
                    require(enrollment.isEmpty() || enrollment.length in 16..512) { "Enter a valid enrollment secret from this computer." }
                    val candidate = ClientStore(this, target.url)
                    require(enrollment.isEmpty() || candidate.read() == null) { "Retry this computer's pending instruction before pairing again." }
                    computers.save(target); renderComputers(); secret.setText(""); dialog.dismiss()
                    if (enrollment.isEmpty()) connect(target, true)
                    else background("Pairing with ${target.name}…") { ticket ->
                        val body = JSONObject().put("enrollment_secret", enrollment).put("client_name", "Chintu Android")
                        // The credential this phone held before, even expired, keeps its chats and notes on the computer.
                        val previous = runCatching { candidate.token() }.getOrNull()
                        val pairing = GatewayApi(target.url)
                        val response = try {
                            pairing.call("POST", "/api/v1/pair", (previous?.let { JSONObject(body.toString()).put("previous_token", it) } ?: body).toString())
                        } catch (e: ApiFailure) {
                            // A gateway before API 1.2.0 refuses the extra field without using up the code.
                            if (previous == null || e.status !in listOf(400, 422)) throw e
                            pairing.call("POST", "/api/v1/pair", body.toString())
                        }
                        candidate.paired(response.getString("client_id"), response.getString("token"))
                        val catalog = loadCatalog(candidate)
                        ui(ticket) { activate(target, candidate, catalog, true) }
                    }
                } catch (failure: Exception) { error.text = failure.message ?: "Check the computer details." }
            }
        }
        showSheet(dialog)
    }
    private fun confirmRemoval(target: Computer, editor: android.app.Dialog) {
        val body = column(padding = 20)
        label(body, "Remove ${target.name}? Its pairing, saved choices and any waiting instruction on this phone are deleted. Tasks already running on the computer keep running.", 15f, ink)
        gap(body)
        val actions = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        body.addView(actions, LinearLayout.LayoutParams(-1, -2))
        val dialog = bottomSheet("Remove computer", body)
        button(actions, "Keep") { dialog.dismiss() }.layoutParams = LinearLayout.LayoutParams(0, -2, 1f).apply { marginEnd = dp(8) }
        button(actions, "Remove", true) { dialog.dismiss(); editor.dismiss(); removeComputer(target) }.layoutParams = LinearLayout.LayoutParams(0, -2, 1f)
        showSheet(dialog)
    }
    private fun removeComputer(target: Computer) {
        val client = ClientStore(this, target.url)
        val wasActive = selectedComputer?.url == target.url
        if (wasActive) {
            epoch++; polling = false; handler.removeCallbacks(poll); pendingReply = null; stopStream()
            connected = false; selectedComputer = null
            store = ClientStore(this, ""); guard = SubmissionGuard(store); cursor = EventCursor(store.cursor)
            projects = emptyList(); capabilities = emptyList(); tasks = emptyList()
            rebuildingSelections = true
            setOptions(project, listOf("Choose workspace")); setOptions(provider, listOf("Choose agent")); setOptions(profile, listOf("Choose permission profile"))
            setOptions(task, listOf("Choose a task")); rebuildingSelections = false
            discovered = emptyList(); discoveryList.removeAllViews()
            discoveryStatus.text = "Pair one computer and the others appear here automatically."
        }
        computers.remove(target.url)
        // Best effort: tell the gateway to revoke this phone before the credential is dropped.
        val token = if (client.isPaired()) try { client.token() } catch (_: Exception) { null } else null
        executor.execute {
            if (token != null) try { GatewayApi(target.url, token).call("DELETE", "/api/v1/clients/me") } catch (_: Exception) { }
            client.forget()
        }
        renderComputers(); updateDestination()
        showStatus("Removed ${target.name}.")
    }
    private data class PairingCode(val url: String, val name: String, val secret: String, val aliases: String)
    /** Chintu QR payload: {"chintu":1,"url":"https://host.tailnet.ts.net","name":"My Mac","aliases":"mac","secret":"…"}. */
    private fun parsePairingCode(raw: String): PairingCode {
        val json = try { JSONObject(raw) } catch (_: Exception) { throw IllegalArgumentException("That QR code isn't a Chintu pairing code.") }
        require(json.optInt("chintu") == 1) { "That QR code isn't a Chintu pairing code." }
        val url = GatewayApi.validateBase(json.optString("url"))
        val secret = json.optString("secret").trim()
        require(secret.length in 16..512) { "This pairing code has expired or is invalid. Show a fresh one on the computer." }
        return PairingCode(url, json.optString("name").trim(), secret, json.optString("aliases").trim())
    }
    /** Uses Google's code scanner, which runs in its own system UI and needs no camera permission here. */
    private fun scanPairingCode(onCode: (PairingCode) -> Unit, onError: (String) -> Unit) {
        val options = com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions.Builder()
            .setBarcodeFormats(com.google.mlkit.vision.barcode.common.Barcode.FORMAT_QR_CODE).build()
        com.google.mlkit.vision.codescanner.GmsBarcodeScanning.getClient(this, options).startScan()
            .addOnSuccessListener { barcode ->
                try { onCode(parsePairingCode(barcode.rawValue.orEmpty())) }
                catch (failure: Exception) { onError(failure.message ?: "Couldn't read that QR code.") }
            }
            .addOnCanceledListener { }
            .addOnFailureListener { failure ->
                android.util.Log.w("Chintu", "QR scan failed", failure)
                onError("Couldn't scan: ${failure.message ?: failure.javaClass.simpleName}. Fill the frame with the code, or enter the details manually.")
            }
    }
    private data class Catalog(val projects: List<JSONObject>, val providers: List<JSONObject>, val tasks: List<JSONObject>, val api: String,
                               val board: Boolean = false, val live: Boolean = false)
    /** The connected gateway's api_version, from /api/v1/info; empty when unknown. */
    private var gatewayApi = ""
    private fun loadCatalog(target: ClientStore): Catalog {
        val client = api(target)
        val p = client.call("GET", "/api/v1/projects").getJSONArray("projects")
        val c = client.call("GET", "/api/v1/capabilities").getJSONArray("providers")
        val info = try { client.call("GET", "/api/v1/info") } catch (e: ApiFailure) { JSONObject() }
        if (Decisions.boardOn(info)) DecisionJob.schedule(applicationContext)
        return Catalog((0 until p.length()).map { p.getJSONObject(it) },
            (0 until c.length()).map { c.getJSONObject(it) }.filter { it.getBoolean("available") && it.optBoolean("continuation") }, loadTasks(client),
            info.optString("api_version"), Decisions.boardOn(info),
            info.optJSONArray("features")?.let { list -> (0 until list.length()).any { list.optString(it) == "live" } } ?: false)
    }
    private fun connect(target: Computer, announce: Boolean) {
        if (busy) { showStatus("One request is still in progress. I'll keep the current destination until it finishes."); scheduleListening(); return }
        val candidate = ClientStore(this, target.url)
        if (!candidate.isPaired()) {
            respond("${target.name} is saved but not paired yet. Scan the QR code shown on that computer to finish pairing.")
            // Offer the pairing form once per session; after that just say it, don't keep taking over the screen.
            if (pairingPrompted.add(target.url)) showComputerDialog(target)
            return
        }
        waitingForRoute = false; handler.removeCallbacks(routeTimeout)
        speech.pause(); handler.removeCallbacks(listenAgain)
        background("Connecting to ${target.name}…") { ticket ->
            val catalog = loadCatalog(candidate)
            ui(ticket) { activate(target, candidate, catalog, announce) }
        }
    }
    private fun activate(target: Computer, candidate: ClientStore, catalog: Catalog, announce: Boolean) {
        val previousDraft = transcript.text.toString()
        store.draft = if (previousDraft.isNotBlank() && VoiceCommand.parse(previousDraft).kind() != VoiceCommand.Kind.TASK) "" else previousDraft
        computers.activate(target.url)
        endLive("Live ended because the computer changed."); liveEnabled = catalog.live
        epoch++; polling = false; handler.removeCallbacks(poll)
        pendingReply = null; discovered = emptyList(); discoveryList.removeAllViews()
        // A yes meant for the last computer must not change this one.
        if (cardQuestion is CardQuestion.Profile) { cardQuestion = null; renderQuestion() }
        discoveryStatus.text = "Looking for other computers visible from ${target.name}…"
        handler.postDelayed({ autoDiscover() }, 300)
        store = candidate; selectedComputer = target; guard = SubmissionGuard(store); cursor = EventCursor(store.cursor)
        cursor.reconnect(); connected = true; projects = catalog.projects; capabilities = catalog.providers; tasks = emptyList()
        gatewayApi = catalog.api
        chatTurns.clear(); chatEvents.clear(); chatExpanded.clear()
        setTranscript(store.draft); reviewPending = store.draft.isNotBlank()
        lastReply = ""; output.text = "Connected to ${target.name}. Ready for your next instruction."
        rebuildingSelections = true
        setOptions(project, listOf("Choose workspace") + projects.map { it.getString("display_name") })
        setOptions(provider, listOf("Choose agent") + capabilities.map { agentName(it.getString("provider")) })
        // Remembered choices win; otherwise pick the obvious defaults so speaking works without a settings trip.
        project.setSelection((projects.indexOfFirst { it.getString("project_id") == store.choice("project") }.takeIf { it >= 0 }
            ?: projects.indexOfFirst { it.getString("project_id") == "home" }.takeIf { it >= 0 } ?: (if (projects.isEmpty()) -1 else 0)) + 1)
        provider.setSelection((capabilities.indexOfFirst { it.getString("provider") == store.choice("provider") }.takeIf { it >= 0 }
            ?: capabilities.indexOfFirst { it.getString("provider") != "scripted" }.takeIf { it >= 0 } ?: (if (capabilities.isEmpty()) -1 else 0)) + 1)
        updateProfiles(); rebuildingSelections = false; replaceTasks(catalog.tasks)
        updateDestination(); renderComputers(); persistChoices(); updateActivityBadge()
        polling = true; if (foreground) handler.post(poll)
        startStream()
        checkAtaria()
        setBoard(catalog.board)
        if (chatOpen) { renderChat(); handler.post { loadChat() } }
        val message = "${target.name} is connected. All new instructions will go there now."
        showStatus(message)
        if (announce) { dismissSheet(); respond(message) }
    }
    private val pairingPrompted = mutableSetOf<String>()
    private var autoRetries = 0
    private var lastListenAttempt = 0L
    /** Delay before another microphone attempt: longer when the speech service itself was the problem. */
    private fun retryDelay(): Long = if (speech.lastError == android.speech.SpeechRecognizer.ERROR_RECOGNIZER_BUSY ||
        speech.lastError == android.speech.SpeechRecognizer.ERROR_CLIENT ||
        speech.lastError == android.speech.SpeechRecognizer.ERROR_SERVER_DISCONNECTED) 1800L else 600L
    /** True from task acceptance until its terminal event; keeps the orb in its working state between phases. */
    private var working = false
    private var workingInstruction = ""
    private var lastUpdateSpokenAt = 0L
    private var lastProgressAt = 0L
    private var lastSpokenUpdate = ""
    private val fillers = listOf("Still on it.", "Give me a few more seconds.", "Almost there, checking one more thing.",
        "Working through it.", "Hang on, nearly done.")
    private val openers = listOf("", "", "Okay. ", "Next, ", "Right now, ", "Now ")
    /** Turns a raw daemon progress line into something short enough to say between tool calls. */
    private fun conversational(kind: String, text: String): String? {
        val line = text.trim(); if (line.isBlank()) return null
        if (kind == "output") return line.split(Regex("(?<=[.!?])\\s+")).firstOrNull()?.take(160)
        val value = line.substringAfter(": ", "").trim()
        return when {
            line.startsWith("Running:") -> {
                val head = value.split(Regex("[;&|]"))[0].trim().split(" ").filter { it.isNotBlank() }
                val tool = head.firstOrNull { it != "cd" && !it.startsWith("~") && !it.startsWith("/") && !it.contains("=") } ?: "a command"
                "running $tool on the computer"
            }
            line.startsWith("Reading:") -> "reading ${value.substringAfterLast('/')}"
            line.startsWith("Editing:") || line.startsWith("Writing:") -> "editing ${value.substringAfterLast('/')}"
            line.startsWith("Finding:") || line.startsWith("Searching:") -> "searching your files"
            line.startsWith("Using: mcp__") -> {
                val server = value.removePrefix("mcp__").substringBefore("__").replace("claude_ai_", "").replace('_', ' ').trim()
                "checking $server"
            }
            line.startsWith("Using:") -> "looking for the right tool"
            line.startsWith("Denied") -> "skipping a step that needs your approval"
            else -> null
        }
    }
    private fun maybeNarrate(updates: List<Pair<String, String>>) {
        if (liveWords != null || !working || !repliesAllowed() || !foreground || inDialog || speech.isListening || speech.isSpeaking) return
        val now = System.currentTimeMillis()
        if (updates.isNotEmpty()) lastProgressAt = now
        val fresh = updates.lastOrNull { it.first == "output" } ?: updates.lastOrNull()
        val phrase = fresh?.let { conversational(it.first, it.second) }
        when {
            phrase != null && phrase != lastSpokenUpdate && now - lastUpdateSpokenAt > 12_000 -> {
                lastSpokenUpdate = phrase; lastUpdateSpokenAt = now
                speech.speak(if (fresh.first == "output") phrase else openers.random() + phrase + ".", language.text.toString())
            }
            now - lastUpdateSpokenAt > 40_000 && now - lastProgressAt > 20_000 -> {
                lastUpdateSpokenAt = now; speech.speak(fillers.random(), language.text.toString())
            }
        }
    }
    private var discoveredAt = 0L
    /** Runs discovery by itself after a connection or when the computers sheet opens; stays silent on the home screen. */
    private fun autoDiscover() {
        if (!foreground || busy || !store.isPaired()) return
        if (System.currentTimeMillis() - discoveredAt < 60_000 && discovered.isNotEmpty()) return
        discover(quiet = true)
    }
    private fun discover(quiet: Boolean = false) {
        if (!store.isPaired()) { if (!quiet) showStatus("Add and pair your first computer, then find its Tailscale peers."); return }
        val origin = store
        discoveryStatus.text = "Looking for computers visible to ${selectedComputer?.name}…"
        background(if (quiet) null else "Finding computers in Tailscale…") { ticket ->
            val result = api(origin).call("GET", "/api/v1/systems")
            val array = result.getJSONArray("systems")
            val found = (0 until array.length()).map { array.getJSONObject(it) }
            ui(ticket) {
                discovered = found; discoveredAt = System.currentTimeMillis(); discoveryList.removeAllViews()
                val saved = computers.all().map { it.url }.toSet()
                val fresh = found.filter { GatewayApi.validateBase(it.getString("gateway_url")) !in saved }
                discoveryStatus.text = when {
                    result.getString("status") != "available" -> "Tailscale discovery is unavailable on this computer. You can still add a private URL manually."
                    fresh.isEmpty() -> "Every computer on your network is already paired."
                    else -> "Tap a computer to pair it. Each one needs Chintu running."
                }
                fresh.forEach { value ->
                    gap(discoveryList, 8)
                    val url = GatewayApi.validateBase(value.getString("gateway_url"))
                    val online = value.getBoolean("online")
                    val row = LinearLayout(this).apply {
                        orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                        setPadding(dp(16), dp(12), dp(16), dp(12)); background = shape(base, 16, Color.rgb(60, 46, 94))
                        isClickable = true; isFocusable = true
                        setOnClickListener { showComputerDialog(null, url, value.getString("name")) }
                    }
                    row.addView(TextView(this).apply { text = if (online) "●" else "○"; textSize = 14f; setTextColor(if (online) Color.rgb(140, 230, 170) else muted) },
                        LinearLayout.LayoutParams(dp(24), -2))
                    val labels = column().apply {
                        label(this, value.getString("name"), 15f, ink, true)
                        label(this, if (online) "Online · tap to pair" else "Offline · tap to pair later", 12f, muted)
                    }
                    row.addView(labels, LinearLayout.LayoutParams(0, -2, 1f))
                    row.addView(TextView(this).apply { text = "›"; textSize = 20f; setTextColor(accent) }, LinearLayout.LayoutParams(-2, -2))
                    discoveryList.addView(row, LinearLayout.LayoutParams(-1, -2))
                }
                if (!quiet) showStatus("Computer discovery finished.")
            }
        }
    }
    private fun api(target: ClientStore = store): GatewayApi {
        check(target.gateway.isNotBlank()) { "Choose a computer first." }
        return GatewayApi(target.gateway, target.token() ?: error("Pair this computer first."))
    }
    /** Every asynchronous UI result is fenced to the destination generation that started it. */
    private fun ui(ticket: Int, action: () -> Unit) { handler.post { if (!isDestroyed && epoch == ticket) action() } }
    private fun background(message: String? = null, work: (Int) -> Unit) {
        if (busy) { showStatus("A request is already in progress."); return }
        val ticket = epoch
        busy = true; message?.let { showStatus(it); setPhase(VoicePhase.THINKING) }
        executor.execute {
            try { work(ticket) } catch (failure: Exception) {
                val error = when (failure) {
                    is ApiFailure -> if (failure.status == 401) "This computer needs pairing again. Open the computer selector."
                        else if (failure.status in listOf(404, 409, 429) && failure.serverMessage.isNotBlank()) failure.serverMessage
                        else "The computer returned ${failure.code}. Your destination hasn't changed."
                    is java.io.IOException -> "Couldn't reach the computer. Check Tailscale and Chintu on that machine. Your destination hasn't changed."
                    is IllegalArgumentException, is IllegalStateException -> failure.message ?: "Couldn't load saved state."
                    else -> "Couldn't complete that request (${failure.javaClass.simpleName})."
                }
                ui(ticket) { showStatus(error); output.text = error; if (!speech.isSpeaking && !speech.isListening) setPhase(VoicePhase.IDLE) }
            } finally {
                handler.post { if (!isDestroyed) {
                    busy = false
                    if (!speech.isSpeaking && !speech.isListening) setPhase(VoicePhase.IDLE)
                    updateDestination(); scheduleListening()
                    if (foreground && ticket != epoch && !connected) {
                        setTranscript(store.draft); reviewPending = store.draft.isNotBlank()
                        selectedComputer?.let { if (store.isPaired()) connect(it, false) }
                    }
                } }
            }
        }
    }
    private fun setOptions(spinner: Spinner, values: List<String>) {
        spinner.adapter = object : ArrayAdapter<String>(this, android.R.layout.simple_spinner_dropdown_item, values) {
            override fun getView(position: Int, convertView: View?, parent: ViewGroup): View =
                (super.getView(position, convertView, parent) as TextView).apply {
                    setTextColor(if (position == 0) muted else ink); textSize = 15f; setPadding(dp(8), dp(12), dp(8), dp(12))
                }
            override fun getDropDownView(position: Int, convertView: View?, parent: ViewGroup): View =
                (super.getDropDownView(position, convertView, parent) as TextView).apply {
                    setTextColor(if (position == 0) muted else ink); textSize = 15f; setPadding(dp(16), dp(14), dp(16), dp(14))
                    setBackgroundColor(if (position == spinner.selectedItemPosition) Color.rgb(50, 36, 82) else Color.TRANSPARENT)
                }
        }
    }
    private fun updateProfiles() {
        if (!::profile.isInitialized) return
        val remembered = store.choice("profile")
        fun profiles(value: JSONObject?): Set<String> {
            val array = value?.optJSONArray("execution_profiles") ?: return emptySet()
            return (0 until array.length()).map { array.getString(it) }.toSet()
        }
        val choices = (profiles(projects.getOrNull(project.selectedItemPosition - 1)) intersect profiles(capabilities.getOrNull(provider.selectedItemPosition - 1))).sorted()
        setOptions(profile, listOf("Choose permission profile") + choices)
        // Default to the least capable profile: inspect is read-only inside the workspace. develop and desktop are
        // deliberate choices made in Settings, never implied.
        // The screen's own workspace offers nothing else, and every risky step in it still asks.
        val fallback = listOf("inspect", "develop", "desktop", "screen").firstOrNull { it in choices }
        profile.setSelection(choices.indexOf(if (remembered in choices) remembered else fallback ?: "") + 1)
    }
    private fun persistChoices() {
        if (selectedComputer == null || !::profile.isInitialized) return
        val selectedProject = projects.getOrNull(project.selectedItemPosition - 1)?.getString("project_id").orEmpty()
        val selectedProvider = capabilities.getOrNull(provider.selectedItemPosition - 1)?.getString("provider").orEmpty()
        val selectedProfile = if (profile.selectedItemPosition > 0) profile.selectedItem.toString() else ""
        store.choose("project", selectedProject); store.choose("provider", selectedProvider); store.choose("profile", selectedProfile)
        runLabel.text = if (selectedProject.isEmpty() || selectedProvider.isEmpty() || selectedProfile.isEmpty()) "Choose workspace, agent & permissions in Settings"
            else "$selectedProject · $selectedProvider · $selectedProfile"
    }
    private fun loadTasks(client: GatewayApi): List<JSONObject> {
        val result = mutableListOf<JSONObject>(); var pageCursor: String? = null; val seen = mutableSetOf<String>()
        do {
            val suffix = pageCursor?.let { "&cursor=" + java.net.URLEncoder.encode(it, "UTF-8") }.orEmpty()
            val page = client.call("GET", "/api/v1/tasks?limit=10$suffix"); val array = page.getJSONArray("tasks")
            for (i in 0 until array.length()) result.add(array.getJSONObject(i))
            pageCursor = if (page.isNull("next_cursor")) null else page.getString("next_cursor")
            check(pageCursor == null || seen.add(pageCursor)) { "The computer repeated a task cursor." }
            check(result.size <= 10_000) { "Task history is too large to load." }
        } while (pageCursor != null)
        return result
    }
    private fun replaceTasks(values: List<JSONObject>) {
        val selected = selectedTask()?.optString("task_id") ?: guard.acceptedTaskId(); tasks = values
        setOptions(task, listOf("Choose a task") + values.map { "${it.getString("task_id").take(8)} · ${it.getString("provider")} · ${it.getString("state")}" })
        if (selected != null) { val index = tasks.indexOfFirst { it.getString("task_id") == selected }; if (index >= 0) task.setSelection(index + 1) }
    }
    private fun selectedTask(): JSONObject? = tasks.getOrNull(task.selectedItemPosition - 1)
    private fun echo() {
        val text = transcript.text.toString().trim(); val origin = store
        if (text.length !in 1..2000) { showStatus("Type or speak a short message first."); return }
        background("Testing the text connection…") { ticket ->
            val reply = api(origin).call("POST", "/api/v1/echo", JSONObject().put("text", text).toString()).getString("text")
            ui(ticket) { lastReply = reply; output.text = "Connection test (no agent): $reply"; showStatus("Your text reached ${selectedComputer?.name}."); showConversation() }
        }
    }
    // --- Event stream: pushes each event as it commits; polling remains the source of truth for the cursor. ---
    private fun startStream() {
        stopStream()
        if (!foreground || !connected || !store.isPaired()) return
        val ticket = epoch; val origin = store
        val token = try { origin.token() } catch (_: Exception) { null } ?: return
        stream = EventStream(origin.gateway, token, cursor.get(),
            { event -> handler.post { if (epoch == ticket && store === origin) onStreamEvent(event) } },
            { state -> handler.post { if (epoch == ticket && store === origin) onStreamState(state) } }).also { it.start() }
    }
    private fun stopStream() { stream?.stop(); stream = null; streamLive = false }
    private fun onStreamState(state: EventStream.State) {
        val wasLive = streamLive
        streamLive = state == EventStream.State.LIVE
        android.util.Log.i("Chintu", "event stream: $state")
        // Either way the poll path catches up: on connect it covers the gap before the stream, on loss it resumes its cadence.
        if (streamLive != wasLive) requestPoll()
        // The stream came back after polling gave up: the computer is reachable again, so reconnect fully.
        if (streamLive && !polling && !busy) selectedComputer?.let { connect(it, false) }
    }
    private fun onStreamEvent(event: JSONObject) {
        // Events still arrive although a poll failed: the computer is reachable, so restore the full connection.
        if (!polling) { if (!busy) selectedComputer?.let { connect(it, false) }; return }
        val kind = event.getString("kind"); val taskId = event.getString("task_id")
        if (kind in setOf("progress", "output", "output_delta") && chatTurns.any { it.getString("task_id") == taskId }) {
            chatEvents.getOrPut(taskId) { ChatTranscript() }.add(event.getLong("event_id"), kind, event.getJSONObject("payload").optString("text"))
            if (chatOpen) { handler.removeCallbacks(renderSoon); handler.postDelayed(renderSoon, 120) }
        }
        // Deltas only feed the chat; anything else takes the normal poll path (speech, activity, snapshots, cursor).
        if (kind != "output_delta") requestPoll()
    }
    /** A prompt poll, at most one about every 0.7 s however fast events arrive. */
    private fun requestPoll() {
        if (!foreground || !polling) return
        handler.removeCallbacks(poll)
        handler.postDelayed(poll, maxOf(150L, 700L - (System.currentTimeMillis() - lastPollAt)))
    }
    // --- Conversations: voice and chat turns share one agent session and working directory. ---
    private fun JSONObject.text(key: String): String = if (isNull(key)) "" else optString(key)
    private fun enc(value: String): String = java.net.URLEncoder.encode(value, "UTF-8")
    private fun shortTitle(text: String): String {
        val line = text.trim().split(Regex("\\s+")).joinToString(" ")
        return if (line.length <= 60) line else line.take(59).trimEnd() + "…"
    }
    private fun stamp(value: String): Long = try { java.time.Instant.parse(value).toEpochMilli() } catch (_: Exception) { 0L }
    private fun folderLabel(path: String) = "📁 " + path.ifEmpty { "workspace root" }
    private fun folderSpoken(path: String) = if (path.isEmpty()) "the workspace" else "the ${path.substringAfterLast('/')} folder"
    /** Workspace, agent and permission profile chosen in Settings; a conversation pins all three. Main thread only. */
    private fun selection(): Triple<String, String, String>? {
        if (!::profile.isInitialized || profile.selectedItemPosition <= 0) return null
        val chosenProject = projects.getOrNull(project.selectedItemPosition - 1)?.getString("project_id") ?: return null
        val chosenProvider = capabilities.getOrNull(provider.selectedItemPosition - 1)?.getString("provider") ?: return null
        return Triple(chosenProject, chosenProvider, profile.selectedItem.toString())
    }
    private fun sameChoice(chat: JSONObject, choice: Triple<String, String, String>) = chat.optString("project_id") == choice.first &&
        chat.optString("provider") == choice.second && chat.optString("execution_profile") == choice.third
    /** [from] is a saved Claude Code or Codex session ({provider, session_id}) the new chat forks. */
    private fun freshChat(choice: Triple<String, String, String>, folder: String, model: String = "", tags: List<String> = emptyList(),
                          from: JSONObject? = null, title: String = "") = JSONObject()
        .put("conversation_id", java.util.UUID.randomUUID().toString()).put("project_id", choice.first).put("provider", choice.second)
        .put("execution_profile", choice.third).put("working_directory", folder).put("title", title).put("created", false)
        .put("model", model).put("tags", JSONArray(tags)).put("active_at", System.currentTimeMillis())
        .apply { from?.let { put("from_session", it) } }
    private fun chatFromServer(value: JSONObject) = JSONObject().put("conversation_id", value.getString("conversation_id"))
        .put("project_id", value.getString("project_id")).put("provider", value.getString("provider"))
        .put("execution_profile", value.getString("execution_profile")).put("working_directory", value.text("working_directory"))
        .put("title", value.text("title")).put("created", true).put("model", value.text("model"))
        .put("tags", value.optJSONArray("tags") ?: JSONArray()).put("active_at", stamp(value.optString("updated_at")))
        .apply { value.optJSONObject("forked_from")?.let { put("forked_from", it) } }
    private fun tagsOf(chat: JSONObject?): List<String> = chat?.optJSONArray("tags")?.let { array -> (0 until array.length()).map { array.getString(it) } }.orEmpty()
    private fun tagName(value: String): String = ChatLabels.tagName(value)
    private fun profileWarning(profile: String): String = when (profile) {
        "desktop" -> "Full access lets the agent work anywhere on ${selectedComputer?.name ?: "the computer"}, outside the workspace. Use it only for tasks you trust."
        "screen" -> "Chintu sees the windows on ${selectedComputer?.name ?: "the computer"} and uses them. Their text goes to Claude. Risky steps wait up to a minute for your tap."
        else -> ""
    }
    private fun profileName(profile: String): String = ChatLabels.profileName(profile)
    private fun modelName(model: String): String = ChatLabels.modelName(model)
    /** True when the connected computer speaks API 1.1.0: notes list, tags, saved sessions, models and restarts. */
    private fun gatewayCurrent() = ChatLabels.apiAtLeast(gatewayApi, "1.1.0")
    private fun needsUpdate(what: String): Boolean {
        if (gatewayCurrent()) return false
        respond("$what needs a newer Chintu on ${selectedComputer?.name ?: "this computer"}. Update it from the Chintu menu or the installer.")
        return true
    }
    /** The chat was just used: the resume questions count quiet time from here. */
    private fun touchChat(id: String? = null) {
        val chat = store.conversation ?: return
        if (id != null && chat.optString("conversation_id") != id) return
        chat.put("active_at", System.currentTimeMillis()); store.conversation = chat
    }
    /** Last activity; a chat saved by an older app has none, so it starts counting now instead of asking at once. */
    private fun activeAt(chat: JSONObject): Long {
        if (!chat.has("active_at")) { chat.put("active_at", System.currentTimeMillis()); store.conversation = chat }
        return chat.optLong("active_at")
    }
    private fun agentName(provider: String) = when (provider) {
        "claude-agent", "claude" -> "Claude Code"; "codex" -> "Codex"; "grok" -> "Grok"; "scripted" -> "Scripted demo"; else -> provider
    }
    private fun modelsOf(provider: String): List<String> = capabilities.firstOrNull { it.getString("provider") == provider }
        ?.optJSONArray("models")?.let { array -> (0 until array.length()).map { array.getString(it) } }.orEmpty()
    /**
     * The conversation the next turn joins, created on the computer first (idempotently, by its client ID).
     * Changing workspace, agent or profile in Settings starts a new one in the same folder when the workspace is unchanged.
     * Runs off the main thread.
     */
    private fun ensureConversation(origin: ClientStore, choice: Triple<String, String, String>): JSONObject {
        var chat = origin.conversation
        if (chat == null || !sameChoice(chat, choice)) {
            val keep = chat?.takeIf { it.optString("project_id") == choice.first }?.text("working_directory").orEmpty()
            chat = freshChat(choice, keep); origin.conversation = chat
        }
        if (chat.optBoolean("created")) return chat
        val body = JSONObject().put("conversation_id", chat.getString("conversation_id")).put("project_id", choice.first)
            .put("provider", choice.second).put("execution_profile", choice.third).put("working_directory", chat.text("working_directory"))
        chat.text("model").takeIf { it.isNotEmpty() }?.let { body.put("model", it) }
        chat.text("title").takeIf { it.isNotEmpty() }?.let { body.put("title", it) }
        tagsOf(chat).takeIf { it.isNotEmpty() }?.let { body.put("tags", JSONArray(it)) }
        chat.optJSONObject("from_session")?.let { body.put("from_session", it) }
        val response = try { api(origin).call("POST", "/api/v1/conversations", body.toString()) } catch (e: ApiFailure) {
            // A vanished folder or a clash cannot be retried as is; the next message starts again at the workspace root.
            if (e.status in listOf(404, 409, 422)) origin.conversation = null
            throw e
        }
        val created = chatFromServer(response.getJSONObject("conversation"))
        origin.conversation = created
        return created
    }
    private fun updateChatHeader() {
        if (!::chatLabel.isInitialized) return
        val chat = if (store.gateway.isBlank()) null else store.conversation
        val title = chat?.text("title")?.ifEmpty { null } ?: "New chat"
        chatLabel.text = "💬  $title  ›"
        chatTitle.text = title
        updateMuteButton()
        val detail = chat?.let { value ->
            listOfNotNull(folderLabel(value.text("working_directory")), profileName(value.optString("execution_profile")),
                value.text("model").takeIf { it.isNotEmpty() }?.let { modelName(it) }).joinToString(" · ") +
                tagsOf(value).joinToString("") { "  #$it" } +
                (value.optJSONObject("forked_from")?.let { "\n↳ from saved session “${it.text("title").ifEmpty { it.optString("session_id").take(8) }}”" }.orEmpty())
        } ?: "Starts with your next message"
        chatSubtitle.text = listOfNotNull(selectedComputer?.name, detail).joinToString("  ·  ")
        updateLive()
    }
    private fun bubble(text: String, mine: Boolean, note: String?, alert: Boolean = false, pending: Boolean = false, extra: View? = null): TextView {
        val row = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; gravity = if (mine) Gravity.END else Gravity.START }
        val body = TextView(this).apply {
            this.text = text; textSize = 15f; setTextColor(if (pending) muted else ink); setLineSpacing(dp(3).toFloat(), 1f)
            maxWidth = (resources.displayMetrics.widthPixels * .78f).toInt(); setPadding(dp(14), dp(10), dp(14), dp(10))
            background = shape(if (mine) Color.rgb(72, 48, 109) else surface, 18, if (alert) Color.rgb(255, 150, 140) else null)
            isClickable = true; isFocusable = true
        }
        row.addView(body, LinearLayout.LayoutParams(-2, -2))
        note?.takeIf { it.isNotBlank() }?.let { row.addView(TextView(this).apply { this.text = it; textSize = 11f; setTextColor(muted); setPadding(dp(6), dp(2), dp(6), 0) }) }
        extra?.let { row.addView(it) }
        chatMessages.addView(row, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(8) })
        return body
    }
    private fun copy(text: String) {
        getSystemService(android.content.ClipboardManager::class.java)?.setPrimaryClip(android.content.ClipData.newPlainText("Chintu", text))
        showStatus("Copied.")
    }
    private val activeStates = setOf("queued", "running", "waiting_for_input", "cancelling")
    /** One quiet line per tool step, so the whole run is visible without crowding the replies. */
    private fun stepLine(text: String) {
        chatMessages.addView(TextView(this).apply {
            this.text = "▸  $text"; textSize = 12f; setTextColor(muted); maxLines = 3; typeface = Typeface.MONOSPACE
            ellipsize = android.text.TextUtils.TruncateAt.END; setPadding(dp(10), dp(4), dp(10), 0)
        }, LinearLayout.LayoutParams(-1, -2))
    }
    /**
     * WhatsApp-style thread: your words on the right; on the left everything the agent does, streamed as it happens
     * (tool steps as quiet lines, reply text growing in its bubble). Tap a reply to hear it, hold it to copy.
     */
    private fun renderChat() {
        if (!::chatMessages.isInitialized) return
        updateChatHeader()
        // Follow new output only while the owner is at the bottom; never pull them away from what they are reading.
        val follow = chatMessages.height == 0 || chatScroll.scrollY + chatScroll.height >= chatMessages.height - dp(96)
        chatMessages.removeAllViews()
        if (chatTurns.isEmpty()) {
            label(chatMessages, "Type below or tap the mic. Whatever you say by voice joins this chat too, and the agent remembers " +
                "everything in it until you start a new chat.", 14f, muted).apply { gravity = Gravity.CENTER; setPadding(dp(12), dp(40), dp(12), dp(12)) }
            return
        }
        chatTurns.forEach { turn ->
            val id = turn.getString("task_id"); val state = turn.getString("state"); val result = turn.optJSONObject("result")
            bubble(turn.optString("instruction"), mine = true, note = timeAgo(stamp(turn.optString("created_at"))))
            val active = state in activeStates
            val segments = chatEvents[id]?.segments().orEmpty()
            var texts = 0
            segments.forEach { segment ->
                if (segment.kind() == ChatTranscript.Kind.STEP) stepLine(segment.text())
                else {
                    texts++
                    val view = bubble(segment.text() + if (segment.open()) " ▍" else "", mine = false, note = null)
                    view.setOnClickListener { speak(segment.text()) }
                    view.setOnLongClickListener { copy(segment.text()); true }
                }
            }
            val summary = result?.optString("summary").orEmpty()
            // The recorded result is its own reply when nothing streamed, or when the run did not succeed.
            if (!active && summary.isNotBlank() && (texts == 0 || state != "succeeded")) {
                val view = bubble(summary, mine = false, note = null, alert = state in setOf("failed", "interrupted"))
                val spoken = result?.optString("speech_text").orEmpty().ifBlank { summary }
                view.setOnClickListener { speak(spoken) }
                view.setOnLongClickListener { copy(summary); true }
            } else if (active && segments.isEmpty()) {
                bubble(when (state) { "queued" -> "Queued, waiting its turn…"; "cancelling" -> "Stopping…"; else -> "Working on it…" },
                    mine = false, note = null, pending = true)
            }
            turn.optJSONObject("pending_input")?.takeIf { active && it.optString("kind") == "approval" }?.let { approvalCard(turn, it) }
            val footer = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            footer.addView(TextView(this).apply {
                text = if (active) (if (state == "cancelling") "stopping…" else "● live") else
                    timeAgo(stamp(turn.optString("updated_at"))) + if (state == "succeeded") "" else " · $state"
                textSize = 11f; setTextColor(if (active) accent else muted); setPadding(dp(6), dp(2), dp(6), 0)
            })
            fun link(label: String, description: String, action: () -> Unit) = footer.addView(TextView(this).apply {
                text = label; textSize = 13f; setTextColor(accent); setPadding(dp(10), dp(6), dp(10), dp(6)); minHeight = dp(36)
                gravity = Gravity.CENTER_VERTICAL; contentDescription = description; setOnClickListener { action() }
            })
            if (active && state != "cancelling") link("Stop", "Stop this request on the computer") { cancelTurn(id) }
            if (!active && segments.isEmpty() && id !in chatExpanded) link("Show full output", "Show every step and the full reply") { loadTurnEvents(id) }
            chatMessages.addView(footer, LinearLayout.LayoutParams(-1, -2))
        }
        if (follow) chatScroll.post { chatScroll.fullScroll(View.FOCUS_DOWN) }
    }
    /** A turn's text events (steps, streamed and finished replies), oldest first and bounded. Off the main thread. */
    private fun fetchTurnEvents(client: GatewayApi, id: String): List<JSONObject> {
        val found = mutableListOf<JSONObject>(); var after = 0L
        do {
            val page = client.call("GET", "/api/v1/events?task_id=$id&after=$after&limit=100"); val array = page.getJSONArray("events")
            for (i in 0 until array.length()) found.add(array.getJSONObject(i))
            val next = page.getLong("next_cursor")
            val more = page.getBoolean("has_more") && next > after
            after = next
        } while (more && found.size < 3000)
        return found
    }
    private fun addTurnEvents(id: String, events: List<JSONObject>) {
        val transcript = chatEvents.getOrPut(id) { ChatTranscript() }
        events.forEach { transcript.add(it.getLong("event_id"), it.getString("kind"), it.getJSONObject("payload").optString("text")) }
    }
    private fun loadTurnEvents(id: String) {
        val origin = store
        chatExpanded.add(id)
        background("Loading the full output…") { ticket ->
            val events = fetchTurnEvents(api(origin), id)
            ui(ticket) { addTurnEvents(id, events); renderChat() }
        }
    }
    /** Reloads the current conversation's turns from the computer (oldest first, newest 200 kept). */
    private fun loadChat() {
        val chat = store.conversation; val origin = store
        if (chat == null || !chat.optBoolean("created") || !connected || !store.isPaired()) { if (chat == null) chatTurns.clear(); renderChat(); return }
        if (busy) { handler.postDelayed({ if (chatOpen) loadChat() }, 800); return }
        val id = chat.getString("conversation_id")
        background { ticket ->
            val client = api(origin)
            val fresh = try { client.call("GET", "/api/v1/conversations/$id") } catch (e: ApiFailure) {
                if (e.status != 404) throw e
                origin.conversation = null
                ui(ticket) { chatTurns.clear(); renderChat(); showStatus("That chat is no longer on the computer. Your next message starts a new one.") }
                return@background
            }
            val turns = mutableListOf<JSONObject>(); var next: String? = null; val seen = mutableSetOf<String>()
            do {
                val suffix = next?.let { "&cursor=" + enc(it) }.orEmpty()
                val page = client.call("GET", "/api/v1/conversations/$id/tasks?limit=100$suffix"); val array = page.getJSONArray("tasks")
                for (i in 0 until array.length()) turns.add(array.getJSONObject(i))
                val cursorValue = if (page.isNull("next_cursor")) null else page.getString("next_cursor")
                check(cursorValue == null || seen.add(cursorValue)) { "The computer repeated a chat cursor." }
                next = cursorValue
            } while (next != null && turns.size < 1000)
            val kept = turns.takeLast(200)
            val backfill = (kept.filter { it.getString("state") in activeStates } + listOfNotNull(kept.lastOrNull()))
                .map { it.getString("task_id") }.distinct().takeLast(5).associateWith { fetchTurnEvents(client, it) }
            ui(ticket) {
                if (origin.conversation?.optString("conversation_id") == id) {
                    val local = origin.conversation?.optLong("active_at") ?: 0L
                    origin.conversation = chatFromServer(fresh).apply { put("active_at", maxOf(local, optLong("active_at"))) }
                    chatTurns = kept.toMutableList()
                    backfill.forEach { (task, events) -> addTurnEvents(task, events); chatExpanded.add(task) }
                    renderChat()
                }
            }
        }
    }
    /** One exact action the computer wants to do, as it will be done. The answer counts once, and only from an unlocked phone. */
    private fun approvalCard(turn: JSONObject, ask: JSONObject) {
        val box = card(chatMessages)
        label(box, "Allow this?", 16f, ink, true); gap(box)
        label(box, ask.optString("question"), 15f).setTextIsSelectable(true); gap(box)
        button(box, "Allow once", primary = true) { answerApproval(turn, ask, true) }; gap(box)
        button(box, "Don't allow") { answerApproval(turn, ask, false) }
    }
    private fun answerApproval(turn: JSONObject, ask: JSONObject, allow: Boolean) {
        if (allow && Decisions.locked(this)) { showStatus("Unlock the phone to allow this."); return }
        val origin = store; val id = turn.getString("task_id")
        background(if (allow) "Allowing it once…" else "Telling the computer no…") { ticket ->
            val client = api(origin)
            val body = JSONObject().put("message_id", java.util.UUID.randomUUID().toString()).put("expected_task_version", turn.getLong("task_version"))
                .put("attempt_id", ask.getString("attempt_id")).put("action_digest", ask.getString("action_digest"))
                .put("decision", if (allow) "allow" else "deny").put("unlocked", !Decisions.locked(this)).toString()
            val late = try { client.call("POST", "/api/v1/tasks/$id/approvals/${ask.getString("request_id")}/decision", body); false }
                catch (e: ApiFailure) { if (e.status != 409 && e.status != 410) throw e; true }
            val task = client.call("GET", "/api/v1/tasks/$id")
            ui(ticket) {
                val index = chatTurns.indexOfFirst { it.getString("task_id") == id }
                if (index >= 0) chatTurns[index] = task
                renderChat()
                showStatus(if (late) "That question was already answered or has expired." else if (allow) "Allowed once." else "Not allowed.")
            }
        }
    }
    private fun cancelTurn(id: String) {
        val origin = store
        if (id == liveTask) closeLive("Stopping.")
        background("Asking the computer to stop…") { ticket ->
            val body = JSONObject().put("message_id", java.util.UUID.randomUUID().toString()).toString()
            val task = api(origin).call("POST", "/api/v1/tasks/$id/cancel", body).getJSONObject("task")
            ui(ticket) {
                val index = chatTurns.indexOfFirst { it.getString("task_id") == id }
                if (index >= 0) chatTurns[index] = task
                renderChat(); showStatus("Asked ${selectedComputer?.name ?: "the computer"} to stop that request.")
            }
        }
    }
    private fun showLicences() {
        val text = try { assets.open("licenses.txt").bufferedReader().use { it.readText() } } catch (_: java.io.IOException) { return }
        val body = column(null, 20)
        label(body, text, 12f, muted).setTextIsSelectable(true)
        openOverlay("Open-source licences", android.widget.ScrollView(this).apply { addView(body) })
    }
    /** A sheet over the chat (chats list, new chat, tools); voice pauses while it is open. */
    private fun openOverlay(title: String, body: View): android.app.Dialog {
        overlay?.dismiss()
        inDialog = true; waitingForRoute = false; handler.removeCallbacks(routeTimeout); handler.removeCallbacks(listenAgain)
        if (::speech.isInitialized) speech.cancelRecognition()
        lateinit var dialog: android.app.Dialog
        dialog = bottomSheet(title, body, tall = true) {
            if (overlay === dialog) overlay = null
            inDialog = (sheet?.isShowing == true && !chatOpen) || audioPicker?.isShowing == true; scheduleListening()
        }
        overlay = dialog
        showSheet(dialog, tall = true)
        return dialog
    }
    private fun showChats(tag: String? = null, cursor: String? = null, earlier: List<JSONObject> = emptyList()) {
        if (!connected || !store.isPaired()) { showStatus("Connect a computer to see its chats."); return }
        val origin = store; val current = gatewayCurrent()
        background("Loading chats…") { ticket ->
            val page = api(origin).call("GET", "/api/v1/conversations?limit=50" + (tag?.let { "&tag=${enc(it)}" } ?: "") +
                (cursor?.let { "&cursor=${enc(it)}" } ?: ""))
            val array = page.getJSONArray("conversations")
            val rows = earlier + (0 until array.length()).map { array.getJSONObject(it) }
            val next = if (page.isNull("next_cursor")) null else page.getString("next_cursor")
            // Every tag on this computer's chats, not only those on the first page.
            val tags = if (current && cursor == null) api(origin).call("GET", "/api/v1/tags").getJSONArray("tags")
                .let { list -> (0 until list.length()).map { list.getJSONObject(it).getString("name") } } else null
            ui(ticket) {
                if (tags != null) knownTags = tags
                val scroller = ScrollView(this); val body = column(scroller, 20)
                lateinit var dialog: android.app.Dialog
                body.addView(chatRow("＋", "New chat", null, "A fresh agent session in a folder you pick", false, false) {
                    dialog.dismiss(); showNewChat()
                }, LinearLayout.LayoutParams(-1, -2))
                gap(body, 8)
                if (knownTags.isNotEmpty()) {
                    val strip = HorizontalScrollView(this).apply { isHorizontalScrollBarEnabled = false }
                    val chips = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
                    strip.addView(chips); body.addView(strip, LinearLayout.LayoutParams(-1, dp(44)))
                    (listOf<String?>(null) + knownTags).forEach { name ->
                        chips.addView(chip(name?.let { "#$it" } ?: "All", name == tag) { dialog.dismiss(); handler.post { showChats(name) } },
                            LinearLayout.LayoutParams(-2, dp(36)).apply { marginEnd = dp(6) })
                    }
                    gap(body, 8)
                }
                if (rows.isEmpty()) label(body, if (tag != null) "No chats tagged #$tag." else "No chats yet on ${selectedComputer?.name ?: "this computer"}. Your first message starts one.", 14f, muted)
                val current = origin.conversation?.optString("conversation_id")
                rows.forEach { value ->
                    val mine = value.getString("conversation_id") == current
                    val title = value.text("title").ifEmpty { "New chat" }
                    val working = value.getString("state") == "working"
                    val last = when { working -> "Working on it…"; else -> value.text("last_text").ifEmpty { "${value.optInt("turns")} messages" } }
                    // The list stays below the chat it opens, so back returns to it; a chat already open below is reused.
                    val row = chatRow(title.take(1).uppercase(), title + tagsOf(value).joinToString("") { "  #$it" },
                        timeAgo(stamp(value.optString("updated_at"))), last, mine, working) {
                        if (chatOpen && sheet?.isShowing == true) dialog.dismiss()
                        selectChat(value)
                    }
                    row.contentDescription = title + (if (mine) ", current chat" else "") + ". " + last
                    row.setOnLongClickListener { showChatActions(value, dialog); true }
                    body.addView(row, LinearLayout.LayoutParams(-1, -2))
                }
                if (next != null) { button(body, "Load more chats") { dialog.dismiss(); handler.post { showChats(tag, next, rows) } }; gap(body, 8) }
                label(body, "Hold a chat to rename or archive it.", 12f, muted)
                dialog = openOverlay("Chats · ${selectedComputer?.name.orEmpty()}" + (tag?.let { " · #$it" } ?: ""), scroller)
                dialog.window?.setLayout(-1, -1)          // the whole screen, as a messaging app's list
            }
        }
    }
    /** One line of the chat list, laid out like a messaging app: initial, name and time, last message. */
    private fun chatRow(initial: String, title: String, time: String?, last: String, mine: Boolean, working: Boolean,
                        open: () -> Unit): LinearLayout {
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(dp(4), dp(10), dp(4), dp(10))
            isClickable = true; isFocusable = true; background = shape(if (mine) surface else base, 16)
            setOnClickListener { open() }
        }
        val hue = floatArrayOf((title.hashCode() and 0x7fffffff) % 360f, .35f, .55f)
        row.addView(TextView(this).apply {
            text = initial; textSize = 19f; gravity = Gravity.CENTER; setTextColor(ink); typeface = Typeface.DEFAULT_BOLD
            background = shape(if (initial == "＋") accent else Color.HSVToColor(hue), 24)
            if (initial == "＋") setTextColor(base)
        }, LinearLayout.LayoutParams(dp(48), dp(48)).apply { marginEnd = dp(14) })
        val text = column()
        row.addView(text, LinearLayout.LayoutParams(0, -2, 1f))
        val head = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        text.addView(head, LinearLayout.LayoutParams(-1, -2))
        head.addView(TextView(this).apply {
            this.text = title; textSize = 16f; setTextColor(if (mine) accent else ink); maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END; typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
        }, LinearLayout.LayoutParams(0, -2, 1f))
        time?.let { head.addView(TextView(this).apply { this.text = it; textSize = 12f; setTextColor(muted) }, LinearLayout.LayoutParams(-2, -2).apply { marginStart = dp(8) }) }
        text.addView(TextView(this).apply {
            this.text = last; textSize = 14f; setTextColor(if (working) accent else muted); maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END; setPadding(0, dp(2), 0, 0)
        }, LinearLayout.LayoutParams(-1, -2))
        return row
    }
    private fun selectChat(value: JSONObject) {
        store.conversation = chatFromServer(value); chatTurns.clear(); chatEvents.clear(); chatExpanded.clear()
        applyChoice(value)
        if (chatOpen && sheet?.isShowing == true) { renderChat(); loadChat() } else showConversation()
    }
    /** Opening an older chat also selects its workspace, agent and profile, so the next message continues it. */
    private fun applyChoice(chat: JSONObject) {
        val projectIndex = projects.indexOfFirst { it.getString("project_id") == chat.getString("project_id") }
        val providerIndex = capabilities.indexOfFirst { it.getString("provider") == chat.getString("provider") }
        if (projectIndex < 0 || providerIndex < 0) {
            showStatus("That chat's workspace or agent isn't offered any more, so your next message starts a new chat."); return
        }
        rebuildingSelections = true
        project.setSelection(projectIndex + 1); provider.setSelection(providerIndex + 1)
        store.choose("profile", chat.getString("execution_profile")); updateProfiles()
        rebuildingSelections = false; persistChoices()
        if (selection()?.third != chat.getString("execution_profile"))
            showStatus("That chat's permission profile isn't offered any more, so your next message starts a new chat.")
    }
    /** Holding a chat in the list: rename it or archive it. */
    private fun showChatActions(value: JSONObject, list: android.app.Dialog) {
        val body = column(padding = 20)
        val dialog = bottomSheet(value.text("title").ifEmpty { "Chat" }, body)
        button(body, "Rename") { dialog.dismiss(); showRenameChat(value, list) }; gap(body, 8)
        button(body, "Archive") { dialog.dismiss(); confirmArchive(value, list) }
        showSheet(dialog)
    }
    /** A new name for a chat, saved on the computer; [list] is the Chats list to refresh, if it is open. */
    private fun showRenameChat(value: JSONObject, list: android.app.Dialog? = null) {
        if (needsUpdate("Renaming a chat")) return
        val body = column(padding = 20)
        val input = field(body, "Chat name", value.text("title"), true)
        gap(body)
        val dialog = bottomSheet("Rename chat", body)
        button(body, "Save", true) {
            val title = input.text.toString().split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString(" ").take(120)
            if (title.isEmpty()) { showStatus("Give the chat a name."); return@button }
            dialog.dismiss()
            val origin = store; val id = value.getString("conversation_id")
            background("Renaming…") { ticket ->
                val saved = api(origin).call("PATCH", "/api/v1/conversations/$id", JSONObject().put("title", title).toString())
                ui(ticket) {
                    origin.conversation?.takeIf { it.optString("conversation_id") == id }?.let { it.put("title", saved.text("title")); origin.conversation = it }
                    renderChat(); showStatus("Renamed to “${saved.text("title")}”.")
                    if (list?.isShowing == true) { list.dismiss(); handler.post { showChats() } }
                }
            }
        }
        gap(body, 8)
        button(body, "Cancel") { dialog.dismiss() }
        showSheet(dialog)
    }
    private fun confirmArchive(value: JSONObject, list: android.app.Dialog) {
        val body = column(padding = 20)
        label(body, "Hide “${value.text("title").ifEmpty { "this chat" }}” from your chats? The computer keeps its history.", 15f); gap(body)
        val dialog = bottomSheet("Archive chat", body)
        button(body, "Archive", true) {
            dialog.dismiss(); list.dismiss()
            val origin = store; val id = value.getString("conversation_id")
            background("Archiving…") { ticket ->
                api(origin).call("DELETE", "/api/v1/conversations/$id")
                ui(ticket) {
                    if (origin.conversation?.optString("conversation_id") == id) { origin.conversation = null; chatTurns.clear(); renderChat() }
                    showStatus("Chat archived.")
                }
            }
        }
        gap(body, 8)
        button(body, "Keep it") { dialog.dismiss() }
        showSheet(dialog)
    }
    /** New chat: a fresh agent session in a folder chosen from the workspace. */
    private fun showNewChat() {
        val choice = selection()
        if (!connected || choice == null) {
            if (!connected) showStatus("Connect a computer first.") else { showStatus("Choose a workspace, agent and permission profile first."); showPage(2) }
            return
        }
        val workspaceName = projects.firstOrNull { it.getString("project_id") == choice.first }?.optString("display_name") ?: choice.first
        val scroller = ScrollView(this); val body = column(scroller, 20)
        label(body, "A new chat starts a fresh agent session. Pick the folder it works in; the chat keeps that folder.", 13f, muted); gap(body)
        lateinit var dialog: android.app.Dialog
        if (projects.size > 1) {
            // Switch workspace here; with Full access on, the computer also offers its home folder.
            label(body, "Workspace", 13f, muted)
            choiceRow(body, projects.map { it.getString("project_id") to it.getString("display_name") }, choice.first) { picked ->
                val index = projects.indexOfFirst { it.getString("project_id") == picked }
                if (picked != choice.first && index >= 0) {
                    rebuildingSelections = true; project.setSelection(index + 1); updateProfiles()
                    rebuildingSelections = false; persistChoices()
                    dialog.dismiss(); handler.post { showNewChat() }
                }
            }
            label(body, "Change the agent in Settings.", 12f, muted); gap(body)
        } else {
            label(body, workspaceName, 15f, ink, true)
            label(body, "Change the workspace or agent in Settings.", 12f, muted); gap(body)
        }
        // Permission: the profiles this workspace and agent offer. Full access appears only when the computer allows it.
        var profileChoice = choice.third
        label(body, "Permission", 13f, muted)
        val offered = (0 until profile.count).drop(1).map { profile.getItemAtPosition(it).toString() }
        val warning = TextView(this)
        choiceRow(body, offered.map { it to profileName(it) }, profileChoice) { picked ->
            profileChoice = picked
            warning.text = profileWarning(picked); warning.visibility = if (warning.text.isEmpty()) View.GONE else View.VISIBLE
        }
        warning.apply {
            text = profileWarning(profileChoice)
            textSize = 12f; setTextColor(Color.rgb(255, 196, 120)); visibility = if (text.isEmpty()) View.GONE else View.VISIBLE
        }
        body.addView(warning)
        if ("desktop" in offered && choice.first != HOME_FOLDER && projects.any { it.getString("project_id") == HOME_FOLDER })
            label(body, "To work in any folder on ${selectedComputer?.name ?: "the computer"}, choose the Home folder workspace above.", 12f, muted)
        if ("desktop" !in offered && "screen" !in offered) label(body, "Full access is off. Turn it on from the Chintu menu on the computer.", 12f, muted)
        gap(body)
        // Model: what the agent offers; the first is its default.
        val models = modelsOf(choice.second)
        var modelChoice = models.firstOrNull().orEmpty()
        if (models.size > 1) {
            label(body, "Model", 13f, muted)
            choiceRow(body, models.map { it to modelName(it) }, modelChoice) { modelChoice = it }
            gap(body)
        }
        val tagsField = field(body, "Tags, e.g. release, research", "", true).apply { visibility = if (gatewayCurrent()) View.VISIBLE else View.GONE }
        gap(body)
        val where = label(body, folderLabel(""), 16f, accent, true); gap(body, 8)
        var current = store.conversation?.takeIf { it.optString("project_id") == choice.first }?.text("working_directory").orEmpty()
        fun picked(): Triple<String, String, String>? {
            if (profileChoice != choice.third) { store.choose("profile", profileChoice); updateProfiles(); persistChoices() }
            return selection().also { if (it == null) showStatus("Choose a workspace, agent and permission profile first.") }
        }
        fun tags() = tagsField.text.toString().split(',').map { tagName(it) }.filter { it.isNotEmpty() }.distinct().take(10)
        button(body, "Start chat in this folder", true) {
            val chosen = picked() ?: return@button
            dialog.dismiss(); startChat(chosen, current, announce = false, model = modelChoice, tags = tags())
        }; gap(body, 8)
        if (gatewayCurrent() && capabilities.any { it.getString("provider") == choice.second && it.optBoolean("fork") })
            button(body, "Continue a saved session from this folder  ›") {
                val chosen = picked() ?: return@button
                showSavedSessions(chosen, current, modelChoice, tags())
            }
        gap(body)
        val list = column(body)
        val origin = store
        fun browse(path: String) {
            background { ticket ->
                val page = try {
                    api(origin).call("GET", "/api/v1/directories?project_id=${enc(choice.first)}&path=${enc(path)}")
                } catch (e: ApiFailure) {
                    if (e.status != 404 || path.isEmpty()) throw e
                    api(origin).call("GET", "/api/v1/directories?project_id=${enc(choice.first)}&path=")
                }
                val entries = page.getJSONArray("entries")
                ui(ticket) {
                    current = page.text("path"); where.text = folderLabel(current); list.removeAllViews()
                    if (!page.isNull("parent")) {
                        val up = page.text("parent")
                        button(list, "↑  Up to ${up.ifEmpty { "workspace root" }}") { handler.post { browse(up) } }; gap(list, 6)
                    }
                    if (entries.length() == 0) label(list, "No folders inside this one.", 13f, muted)
                    for (i in 0 until entries.length()) {
                        val entry = entries.getJSONObject(i)
                        button(list, "📁  ${entry.getString("name")}  ›") { handler.post { browse(entry.getString("path")) } }; gap(list, 6)
                    }
                    if (page.optBoolean("truncated")) label(list, "Only the first 500 folders are shown.", 12f, muted)
                }
            }
        }
        dialog = openOverlay("New chat", scroller)
        browse(current)
    }
    /** A choice of one, drawn as chips; [onPick] gets the chosen key. */
    private fun choiceRow(parent: LinearLayout, options: List<Pair<String, String>>, selected: String, onPick: (String) -> Unit) {
        val strip = HorizontalScrollView(this).apply { isHorizontalScrollBarEnabled = false }
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        strip.addView(row); parent.addView(strip, LinearLayout.LayoutParams(-1, dp(48)))
        var current = selected
        fun draw() {
            row.removeAllViews()
            options.forEach { (key, name) ->
                row.addView(chip(name, key == current) { current = key; onPick(key); draw() }, LinearLayout.LayoutParams(-2, dp(40)).apply { marginEnd = dp(6) })
            }
        }
        draw()
    }
    private fun chip(text: String, selected: Boolean, action: () -> Unit): TextView = TextView(this).apply {
        this.text = text; textSize = 13f; gravity = Gravity.CENTER; setPadding(dp(14), 0, dp(14), 0)
        setTextColor(if (selected) base else ink); background = shape(if (selected) accent else Color.rgb(38, 28, 61), 20)
        isClickable = true; isFocusable = true; isSelected = selected
        contentDescription = text + if (selected) ", selected" else ""; setOnClickListener { action() }
    }
    /** Claude Code and Codex sessions saved for this folder on the computer; picking one forks it into a new chat. */
    private fun showSavedSessions(choice: Triple<String, String, String>, folder: String, model: String, tags: List<String>) {
        val origin = store
        background("Looking for saved sessions…") { ticket ->
            val page = api(origin).call("GET", "/api/v1/sessions?project_id=${enc(choice.first)}&working_directory=${enc(folder)}")
            val array = page.getJSONArray("sessions")
            val all = (0 until array.length()).map { array.getJSONObject(it) }
            // A chat runs one agent, so only that agent's sessions can be continued; the rest are only counted.
            val rows = all.filter { it.getString("provider") == choice.second }
            val others = all.size - rows.size
            ui(ticket) {
                val scroller = ScrollView(this); val body = column(scroller, 20)
                label(body, "The new chat starts from a copy of the session; the original stays as it was. A session you gave me with /chintu-control goes on as it is.", 13f, muted); gap(body)
                if (others > 0) { label(body, "$others saved session${if (others == 1) " belongs" else "s belong"} to another agent and can't continue here.", 12f, muted); gap(body, 8) }
                lateinit var dialog: android.app.Dialog
                if (rows.isEmpty()) label(body, "No saved sessions for ${folderSpoken(page.text("working_directory"))}.", 14f, muted)
                rows.forEach { session ->
                    val handover = session.text("handover")
                    val usable = session.optBoolean("available") && handover != "open"
                    val row = column(padding = 14).apply { background = shape(surface, 18); isClickable = usable; isFocusable = usable; alpha = if (usable) 1f else .55f }
                    label(row, session.text("title").ifEmpty { session.getString("session_id").take(8) }, 15f, ink, true).apply { maxLines = 2; ellipsize = android.text.TextUtils.TruncateAt.END }
                    label(row, listOf(agentName(session.getString("provider")), "${session.optInt("messages")} messages",
                        timeAgo(stamp(session.optString("updated_at")))).joinToString(" · "), 12f, muted)
                    if (handover == "ready") label(row, "Handed over: continues this session", 12f, accent)
                    if (handover == "open") label(row, "Still open in a terminal. Exit it there first.", 12f, muted)
                    else if (!usable) label(row, session.text("reason").ifEmpty { "This session can't be continued here." }, 12f, muted)
                    if (usable) row.setOnClickListener {
                        dialog.dismiss()
                        val from = JSONObject().put("provider", session.getString("provider")).put("session_id", session.getString("session_id"))
                            .apply { if (handover == "ready") put("same", true) }
                        startChat(choice, page.text("working_directory"), announce = false, model = model, tags = tags, from = from,
                            title = session.text("title").take(120))
                    }
                    body.addView(row, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = dp(8) })
                }
                dialog = openOverlay("Saved sessions", scroller)
            }
        }
    }
    private fun startChat(choice: Triple<String, String, String>, folder: String, announce: Boolean, model: String = "",
                          tags: List<String> = emptyList(), from: JSONObject? = null, title: String = "") {
        val origin = store
        origin.conversation = freshChat(choice, folder, model, tags, from, title); chatTurns.clear(); chatEvents.clear(); chatExpanded.clear(); renderChat()
        resumeQuestion = null; heldInstruction = null; renderQuestion()
        background("Starting a new chat…") { ticket ->
            val chat = ensureConversation(origin, choice)
            ui(ticket) {
                renderChat()
                val message = if (from?.optBoolean("same") == true) "I'm continuing ${title.ifEmpty { "that session" }} where the terminal left off."
                    else if (from != null) "Continuing ${title.ifEmpty { "that session" }} in a new chat. The original session stays as it was."
                    else "New chat in ${folderSpoken(chat.text("working_directory"))}${chat.text("model").takeIf { it.isNotEmpty() }?.let { " with ${modelName(it)}" }.orEmpty()}. I'm starting fresh."
                if (announce) respond(message) else { showStatus(message); handler.post { showConversation() } }
            }
        }
    }
    /** The current chat's tags, saved on the computer. */
    private fun saveTags(tags: List<String>, done: (List<String>) -> Unit) {
        val origin = store
        val chat = origin.conversation?.takeIf { it.optBoolean("created") }
            ?: run { respond("Send a first message, then tag the chat."); return }
        if (needsUpdate("Tagging a chat")) return
        val id = chat.getString("conversation_id")
        background("Saving tags…") { ticket ->
            val saved = api(origin).call("PATCH", "/api/v1/conversations/$id", JSONObject().put("tags", JSONArray(tags)).toString())
            ui(ticket) {
                origin.conversation?.takeIf { it.optString("conversation_id") == id }?.let { it.put("tags", saved.optJSONArray("tags") ?: JSONArray()); origin.conversation = it }
                renderChat(); done(tagsOf(saved))
            }
        }
    }
    private fun tagChat(name: String) {
        val tag = tagName(name)
        val current = tagsOf(store.conversation)
        if (tag in current) { respond("This chat is already tagged $tag."); return }
        if (current.size >= 10) { respond("A chat can have ten tags. Remove one on screen first."); return }
        saveTags(current + tag) { respond("Tagged this chat $tag.") }
    }
    private fun showTagChat() {
        val chat = store.conversation?.takeIf { it.optBoolean("created") }
        if (chat == null) { showStatus("Send a first message, then tag the chat."); return }
        if (needsUpdate("Tagging a chat")) return
        val body = column(padding = 20)
        var tags = tagsOf(chat)
        label(body, "Tags group chats in the Chats list. Tap a tag to remove it.", 13f, muted); gap(body, 8)
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val strip = HorizontalScrollView(this).apply { isHorizontalScrollBarEnabled = false; addView(row) }
        body.addView(strip, LinearLayout.LayoutParams(-1, dp(48)))
        fun draw() {
            row.removeAllViews()
            if (tags.isEmpty()) row.addView(TextView(this).apply { text = "No tags yet."; textSize = 13f; setTextColor(muted) })
            tags.forEach { tag -> row.addView(chip("#$tag  ×", true) { tags = tags - tag; draw() }, LinearLayout.LayoutParams(-2, dp(40)).apply { marginEnd = dp(6) }) }
        }
        draw()
        val input = field(body, "Add a tag", "", true)
        gap(body, 8)
        button(body, "Add") {
            val tag = tagName(input.text.toString())
            if (tag.isNotEmpty() && tag !in tags && tags.size < 10) { tags = tags + tag; input.setText(""); draw() }
        }
        gap(body)
        val dialog = bottomSheet("Tags", body, page = true)
        button(body, "Save", true) {
            val tag = tagName(input.text.toString())
            if (tag.isNotEmpty() && tag !in tags && tags.size < 10) tags = tags + tag
            dialog.dismiss(); saveTags(tags) { showStatus(if (it.isEmpty()) "Tags removed." else "Tagged ${it.joinToString(", ") { t -> "#$t" }}.") }
        }
        showSheet(dialog)
    }
    /**
     * "Chintu, new chat [in FOLDER] [with MODEL]": the folder is matched by its exact name at the top of the workspace or
     * in the current folder; the model by its family (opus, sonnet, haiku) among those the agent offers.
     */
    private fun startChatByVoice(folder: String?, family: String? = null) {
        val choice = selection()
        if (selectedComputer == null || !connected || choice == null) {
            respond(if (!connected) "Connect a computer first, then ask me for a new chat." else "Choose a workspace and permission profile in Settings first.")
            return
        }
        val model = family?.let { ChatLabels.modelForFamily(modelsOf(choice.second), it) }
        if (family != null && model == null) { respond("This agent doesn't offer $family on ${selectedComputer?.name ?: "this computer"}."); return }
        val keep = store.conversation?.takeIf { it.optString("project_id") == choice.first }?.text("working_directory").orEmpty()
        if (folder == null) { startChat(choice, keep, announce = true, model = model.orEmpty()); return }
        val origin = store
        background("Looking for the $folder folder…") { ticket ->
            val candidates = linkedMapOf<String, String>()
            for (base in listOf("", keep).distinct()) {
                val page = try {
                    api(origin).call("GET", "/api/v1/directories?project_id=${enc(choice.first)}&path=${enc(base)}")
                } catch (e: ApiFailure) { if (e.status == 404) continue else throw e }
                if (base.isNotEmpty()) candidates.putIfAbsent(base, base.substringAfterLast('/'))
                val entries = page.getJSONArray("entries")
                for (i in 0 until entries.length()) entries.getJSONObject(i).let { candidates.putIfAbsent(it.getString("path"), it.getString("name")) }
            }
            val match = DestinationMatcher.match(folder, candidates.filter { VoiceCommand.normalize(it.value).isNotEmpty() }
                .map { (path, name) -> DestinationMatcher.Destination(path, name, "") })
            ui(ticket) {
                when (match.status()) {
                    DestinationMatcher.Status.MATCHED -> handler.post { startChat(choice, match.destination().id(), announce = true, model = model.orEmpty()) }
                    DestinationMatcher.Status.AMBIGUOUS -> respond("More than one folder is called $folder. Pick the one you mean on screen.")
                    else -> respond("I couldn't find a folder called $folder. Say Chintu, new chat, or pick a folder on screen.")
                }
            }
        }
    }
    // --- Board (phase 1): Cards, the decisions waiting on the owner, and card phrases. Hidden unless the gateway's
    // /api/v1/info lists "board" in features, so an older gateway shows nothing new. ---
    private fun setBoard(on: Boolean) {
        boardEnabled = on; handler.removeCallbacks(decisionPoll)
        if (!on) { decisionsPending = 0; openBoardOnConnect = false; if (cardQuestion != null) { cardQuestion = null; renderQuestion() } }
        updateCardsButton()
        if (boardBody != null) { if (on) refreshBoard() else boardPages.toList().forEach { it.dismiss() } }
        if (!on) return
        handler.post(decisionPoll)
        if (openBoardOnConnect) { openBoardOnConnect = false; handler.postDelayed({ if (foreground) showBoard() }, 300) }
    }
    private fun updateCardsButton() {
        if (!::cardsButton.isInitialized) return
        cardsButton.visibility = if (boardEnabled) View.VISIBLE else View.GONE
        cardsButton.text = if (decisionsPending > 0) "📋$decisionsPending" else "📋"
        cardsButton.contentDescription = "Cards: your board" + if (decisionsPending > 0) ", $decisionsPending waiting on you" else ""
    }
    /** About every 30 s while the app is in front and connected, right after it connects, and after each turn. */
    private fun pollDecisions() {
        handler.removeCallbacks(decisionPoll)
        if (!foreground || !connected || !boardEnabled || !store.isPaired()) return
        val origin = store; val ticket = epoch; val computer = selectedComputer?.name ?: "your computer"
        executor.execute {
            val result = try { Decisions.poll(this, origin.gateway, api(origin)) } catch (_: Exception) { null }
            val news = try { Decisions.announce(this, origin.gateway, computer, api(origin)) } catch (_: Exception) { false }
            ui(ticket) {
                if (result != null) { decisionsPending = result.pending; updateCardsButton(); onNewDecisions(result.fresh) }
                if (news) boardBody?.let { refreshBoard() }
                if (foreground && boardEnabled) { handler.removeCallbacks(decisionPoll); handler.postDelayed(decisionPoll, 30_000) }
            }
        }
    }
    /** In front the app tells the owner itself; an add_card proposed during a voice chat is read back for a yes or no. */
    private fun onNewDecisions(fresh: List<JSONObject>) {
        if (fresh.isEmpty()) return
        boardBody?.let { refreshBoard() }
        val proposal = fresh.firstOrNull { it.optString("kind") == "add_card" }
        val voiceChat = !noteMode && System.currentTimeMillis() - lastVoiceAt < 5 * 60_000
        if (proposal != null && voiceChat && cardQuestion == null && resumeQuestion == null) { askDecision(proposal); return }
        val first = fresh.first().optString("title")
        showStatus(if (fresh.size == 1) "Waiting on you: $first. Open 📋 Cards." else "${fresh.size} decisions are waiting on you in 📋 Cards.")
    }
    private fun askDecision(decision: JSONObject, attempt: Int = 0) {
        // Let a reply that is still being read finish first.
        if (::speech.isInitialized && speech.isSpeaking && attempt < 60) { handler.postDelayed({ if (foreground) askDecision(decision, attempt + 1) }, 1000); return }
        if (cardQuestion != null || resumeQuestion != null || inDialog) { showStatus("A card proposal is waiting on you in 📋 Cards."); return }
        val detail = decision.optString("detail").trim().let { if (it.isEmpty() || it.endsWith(".")) it else "$it." }
        askCard(CardQuestion.Decision(decision.getString("decision_id"), decision.optJSONObject("policy")?.optBoolean("needs_unlock") ?: false),
            "${decision.optString("title").trimEnd('.')}. $detail Add it? Yes or no.".replace("  ", " "))
    }
    private fun askCard(question: CardQuestion, text: String) {
        cardQuestion = question; cardQuestionText = text; renderQuestion(); respond(text)
    }
    /** The owner said something else: a phrase's card is not added; a decision stays pending on the board. */
    private fun dropCardQuestion(spoken: Boolean) {
        val question = cardQuestion ?: return
        cardQuestion = null; renderQuestion()
        val line = when (question) {
            is CardQuestion.Phrase -> "Card not added."
            is CardQuestion.Decision -> "The card proposal is still waiting in 📋 Cards."
            is CardQuestion.Profile -> "Permissions stay as they were."
        }
        if (spoken) respond(line) else showStatus(line)
    }
    private fun answerCardQuestion(question: CardQuestion, yes: Boolean) {
        if (cardQuestion !== question) return
        cardQuestion = null; renderQuestion()
        when (question) {
            is CardQuestion.Phrase -> if (yes) postCard(question.card) else respond("Okay, not added.")
            is CardQuestion.Decision -> answerDecision(question.id, yes, question.needsUnlock) { respond(it) }
            is CardQuestion.Profile -> if (yes) setProfile(question.wanted) else respond("Okay, permissions stay as they were.")
        }
    }
    // --- App actions: said to the phone ("Chintu, quiet mode on") or suggested by the agent with its reply (FR-38). ---
    /** The agent's suggestions, after its reply was read. Anything this app does not know is ignored. */
    private fun performAgentActions(actions: List<AppAction>, ticket: Int, attempt: Int = 0) {
        if (actions.isEmpty() || ticket != epoch || !foreground) return
        val wait = pendingReply != null || busy || inDialog || (::speech.isInitialized && (speech.isSpeaking || speech.isListening))
        if (wait) {
            if (attempt < 120) handler.postDelayed({ performAgentActions(actions, ticket, attempt + 1) }, 1000)
            return
        }
        if (noteMode || cardQuestion != null || resumeQuestion != null) { showStatus("The agent suggested a change in the app, but you were busy. Ask again if you still want it."); return }
        performAppAction(actions.first())
        // Switching computers changes the epoch, so what was suggested for the old one ends there.
        if (actions.size > 1) handler.postDelayed({ performAgentActions(actions.drop(1), ticket) }, 1000)
    }
    private fun performAppAction(action: AppAction) {
        when (action.kind()) {
            AppAction.Kind.START_NOTE -> startNote(action.value())
            AppAction.Kind.NEW_CHAT -> startChatByVoice(null)
            AppAction.Kind.QUIET_MODE -> {
                // Say it while speech is still allowed: before quiet mode starts, after it ends.
                if (action.on()) { respond("Quiet mode is on."); quiet.isChecked = true } else { quiet.isChecked = false; respond("Quiet mode is off.") }
                preferences.edit().putBoolean("quiet", quiet.isChecked).apply()
            }
            AppAction.Kind.READ_ALOUD -> {
                autoSpeech.isChecked = action.on(); preferences.edit().putBoolean("auto_speech", action.on()).apply()
                respond(if (action.on()) "I'll read replies aloud." else "Replies stay on screen.")
            }
            AppAction.Kind.SWITCH_COMPUTER -> action.value()?.let { switchByName(it) }
            AppAction.Kind.SET_PROFILE -> askProfile(action.value().orEmpty())
            AppAction.Kind.READ_AGAIN -> if (lastReply.isBlank()) respond("There's nothing to read yet.") else speak(lastReply)
        }
    }
    /** Fewer permissions apply at once. More always need the owner's yes, whoever asked. */
    private fun askProfile(wanted: String) {
        if (!connected || selection() == null) { respond("Connect a computer and choose a workspace first."); return }
        if ((0 until profile.count).none { profile.getItemAtPosition(it).toString() == wanted }) {
            respond("${profileName(wanted)} isn't allowed for this workspace on ${selectedComputer?.name ?: "this computer"}."); return
        }
        val current = selection()?.third
        if (current == wanted) { respond("This is already ${profileName(wanted)}."); return }
        if (AppAction.widens(current, wanted)) askCard(CardQuestion.Profile(wanted), "Switch to ${profileName(wanted)}? The agent will be able to do more. Yes or no.")
        else setProfile(wanted)
    }
    private fun setProfile(wanted: String) {
        val index = (0 until profile.count).firstOrNull { profile.getItemAtPosition(it).toString() == wanted }
        if (!connected || index == null) { respond("I couldn't change the permissions."); return }
        profile.setSelection(index); persistChoices()
        respond("${profileName(wanted)} from your next message, in a new chat.")
    }
    private fun appActions(result: JSONObject): List<AppAction> {
        val array = result.optJSONArray("app_actions") ?: return emptyList()
        return (0 until minOf(array.length(), 5)).mapNotNull { i ->
            array.optJSONObject(i)?.let { AppAction.fromAgent(it.text("action"), it.text("value")) }
        }
    }
    private fun postCard(card: CardPhrase) {
        val origin = store; val ticket = epoch
        val body = JSONObject().put("submission_key", java.util.UUID.randomUUID().toString()).put("title", card.title())
            .put("label", card.label()).put("assign_to_agent", card.assignToAgent())
        executor.execute {
            try {
                api(origin).call("POST", "/api/v1/cards", body.toString())
                ui(ticket) { respond(if (card.assignToAgent()) "Added for an agent: ${card.title()}." else "Added to your board: ${card.title()}."); refreshBoard() }
            } catch (failure: Exception) { ui(ticket) { respond("I couldn't add the card. " + boardFailure(failure)) } }
        }
    }
    /** Approve or deny from the app; unlocked is whether the phone is unlocked right now. */
    private fun answerDecision(id: String, approve: Boolean, needsUnlock: Boolean, done: (String) -> Unit) {
        val unlocked = !Decisions.locked(this)
        if (!CardBoard.answerFromNotification(approve, needsUnlock, !unlocked)) { done("Unlock your phone to approve that."); return }
        val origin = store; val ticket = epoch
        executor.execute {
            try {
                Decisions.answer(api(origin), id, approve, unlocked)
                ui(ticket) {
                    Decisions.cancel(this, id); decisionsPending = maxOf(0, decisionsPending - 1); updateCardsButton()
                    done(if (approve) "Approved." else "Denied."); refreshBoard()
                }
            } catch (failure: Exception) { ui(ticket) { done("That answer wasn't saved. " + boardFailure(failure)); refreshBoard() } }
        }
    }
    private fun boardFailure(failure: Exception): String = when (failure) {
        is ApiFailure -> when {
            failure.code == "board_disabled" -> "The board is turned off on this computer."
            failure.status == 409 -> failure.serverMessage.ifBlank { "It changed on the computer; showing the latest." }
            failure.serverMessage.isNotBlank() -> failure.serverMessage
            else -> "The computer returned ${failure.code}."
        }
        is java.io.IOException -> "Couldn't reach the computer."
        else -> failure.message ?: failure.javaClass.simpleName
    }
    /** Board pages stack like other pages (‹ and back return to the one below) and pause listening while open. */
    private val boardPages = mutableListOf<android.app.Dialog>()
    private fun boardPage(title: String, body: View, onClose: () -> Unit = {}): android.app.Dialog {
        inDialog = true; waitingForRoute = false; handler.removeCallbacks(routeTimeout); handler.removeCallbacks(listenAgain)
        if (::speech.isInitialized) speech.cancelRecognition()
        lateinit var dialog: android.app.Dialog
        dialog = bottomSheet(title, body, tall = true) {
            boardPages.remove(dialog)
            inDialog = boardPages.isNotEmpty() || overlay?.isShowing == true || (sheet?.isShowing == true && !chatOpen) || audioPicker?.isShowing == true
            onClose(); scheduleListening()
        }
        boardPages.add(dialog); showSheet(dialog, tall = true)
        return dialog
    }
    /** Runs off the main thread and comes back only to the same connection; failures go to the status line. */
    private fun <T> boardLoad(work: (GatewayApi) -> T, failed: (Exception) -> Unit = {}, done: (T) -> Unit) {
        if (!connected || !store.isPaired()) { showStatus("Connect a computer to see its cards."); return }
        val origin = store; val ticket = epoch
        executor.execute {
            try { val value = work(api(origin)); ui(ticket) { done(value) } }
            catch (failure: Exception) { ui(ticket) { showStatus(boardFailure(failure)); failed(failure) } }
        }
    }
    private class BoardData(val cards: JSONObject, val decisions: JSONObject)
    private var boardBody: LinearLayout? = null
    private fun loadBoard(client: GatewayApi) = BoardData(client.call("GET", "/api/v1/cards?limit=200"),
        client.call("GET", "/api/v1/decisions?state=pending&limit=50"))
    private fun showBoard() {
        if (!boardEnabled) return
        showStatus("Loading cards from ${selectedComputer?.name ?: "the computer"}…")
        boardLoad({ loadBoard(it) }) { data ->
            boardBody?.let { renderBoard(it, data); return@boardLoad }
            val scroller = ScrollView(this); val body = column(scroller, 20)
            boardBody = body
            renderBoard(body, data)
            boardPage("Cards · ${selectedComputer?.name.orEmpty()}", scroller) { boardBody = null }
            showStatus("")
        }
    }
    private fun refreshBoard() { if (boardBody != null) boardLoad({ loadBoard(it) }) { data -> boardBody?.let { renderBoard(it, data) } } }
    private fun localDay(stampText: String): String = try {
        java.time.Instant.parse(stampText).atZone(java.time.ZoneId.systemDefault()).toLocalDate().toString()
    } catch (_: Exception) { "" }
    private fun renderBoard(body: LinearLayout, data: BoardData) {
        body.removeAllViews()
        val raw = data.cards.getJSONArray("cards")
        val cards = (0 until raw.length()).map { raw.getJSONObject(it) }
        val byId = cards.associateBy { it.getString("card_id") }
        val counts = data.cards.optJSONObject("counts")?.let { c -> c.keys().asSequence().associateWith { c.optInt(it) } }.orEmpty()
        val decisionList = data.decisions.getJSONArray("decisions").let { list -> (0 until list.length()).map { list.getJSONObject(it) } }
            .filter { it.optString("state") == "pending" }
        Decisions.prune(this, store.gateway, decisionList.map { it.getString("decision_id") }.toSet())
        decisionsPending = data.decisions.optInt("pending", decisionList.size); updateCardsButton()
        val decided = decisionList.mapNotNull { it.text("card_id").ifEmpty { null } }.toSet()
        button(body, "＋  Add card", true) { showAddCard() }
        gap(body, 8); button(body, "Agents: runs, limits and trust") { showAgents() }
        val today = java.time.LocalDate.now().toString()
        val groups = CardBoard.group(cards.map { card ->
            CardBoard.Entry(card.getString("card_id"), card.getString("title"), card.getString("label"), card.getString("status"),
                card.optJSONObject("source")?.optString("kind").orEmpty(), card.optBoolean("assign_to_agent"), localDay(card.optString("updated_at")))
        }, counts, today)
        groups.forEach { group ->
            val waiting = group.column() == CardBoard.Column.WAITING
            val rows = if (waiting) group.cards().filter { it.id() !in decided } else group.cards()
            val count = if (waiting) maxOf(group.count(), decisionList.size + rows.size) else group.count()
            gap(body, 16)
            label(body, "${group.column().title} · $count", 17f, if (waiting && count > 0) accent else ink, true)
            gap(body, 4)
            if (waiting) decisionList.forEach { decisionRow(body, it, it.text("card_id").let { id -> byId[id] }) }
            rows.forEach { entry -> cardRow(body, entry) }
            if (rows.isEmpty() && !(waiting && decisionList.isNotEmpty())) label(body, "Nothing here.", 13f, muted)
        }
        if (!data.cards.isNull("next_cursor")) { gap(body); label(body, "Showing the ${cards.size} most recently changed cards.", 12f, muted) }
        gap(body); label(body, "Only cards ticked for an agent are picked up by one. Tap a card to see it and change it.", 12f, muted)
    }
    private fun decisionRow(parent: LinearLayout, decision: JSONObject, card: JSONObject?) {
        val box = column(padding = 12).apply { background = shape(surface, 16, accent) }
        parent.addView(box, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = dp(8) })
        label(box, decision.optString("title"), 15f, ink, true)
        decision.text("detail").takeIf { it.isNotEmpty() }?.let { label(box, it, 13f, muted) }
        val needsUnlock = decision.optJSONObject("policy")?.optBoolean("needs_unlock") ?: false
        val kind = when (decision.optString("kind")) {
            "accept_result" -> "Accept the result"; "trust_label" -> "Stop asking about this kind of card"; else -> "Add this card"
        }
        label(box, kind + if (needsUnlock) " · approve needs the phone unlocked" else "", 12f, muted)
        if (card != null) {
            box.isClickable = true; box.setOnClickListener { showCard(card.getString("card_id")) }
        }
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.END }
        box.addView(row, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(6) })
        val id = decision.getString("decision_id")
        listOf("Deny" to false, "Approve" to true).forEach { (name, approve) ->
            row.addView(pill(name, "$name: ${decision.optString("title")}") {
                answerDecision(id, approve, needsUnlock) { showStatus(it) }
            }, LinearLayout.LayoutParams(-2, dp(40)).apply { marginStart = dp(6) })
        }
    }
    private fun cardRow(parent: LinearLayout, entry: CardBoard.Entry) {
        val box = column(padding = 12).apply {
            background = shape(surface, 16); isClickable = true; isFocusable = true
            setOnClickListener { showCard(entry.id()) }
        }
        parent.addView(box, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = dp(8) })
        label(box, entry.title(), 15f, ink, true).apply { maxLines = 2; ellipsize = android.text.TextUtils.TruncateAt.END }
        val meta = listOf(entry.label(), CardBoard.sourceName(entry.sourceKind()), if (entry.assignToAgent()) "for an agent" else "for you")
            .filter { it.isNotEmpty() }.joinToString(" · ")
        label(box, meta, 12f, muted)
        box.contentDescription = "${entry.title()}. $meta"
    }
    private fun showCard(id: String) {
        boardLoad({ it.call("GET", "/api/v1/cards/$id") }) { card ->
            val scroller = ScrollView(this); val body = column(scroller, 20)
            renderCard(body, card)
            boardPage("Card", scroller) { refreshBoard() }
        }
    }
    /** What each agent did in the last 30 days, today's limits for cards, and which results no longer wait for the owner. */
    private fun showAgents() {
        boardLoad({ it.call("GET", "/api/v1/agents") }) { found ->
            val scroller = ScrollView(this); val body = column(scroller, 20)
            renderAgents(body, found); boardPage("Agents", scroller)
        }
    }
    private fun amount(value: JSONObject, name: String) = if (value.isNull(name)) "not reported" else "%,d".format(value.getLong(name))
    private fun renderAgents(body: LinearLayout, found: JSONObject) {
        body.removeAllViews()
        found.optJSONObject("limits")?.let { limits ->
            label(body, "Cards today", 17f, ink, true); gap(body, 4)
            label(body, "${limits.getInt("runs_today")} of ${limits.getInt("runs_per_day")} runs", 14f, ink)
            label(body, amount(limits, "tokens_today") + " tokens" + if (limits.isNull("tokens_per_day")) "" else " of ${amount(limits, "tokens_per_day")}", 14f, ink)
            if (limits.optBoolean("reached")) label(body, "The limit is reached. Other cards wait until tomorrow; your chats go on.", 13f, accent)
            gap(body, 16)
        }
        label(body, "Last ${found.getInt("days")} days", 17f, ink, true); gap(body, 4)
        val agents = found.getJSONArray("agents")
        if (agents.length() == 0) label(body, "No agent has run yet.", 14f, muted)
        (0 until agents.length()).map { agents.getJSONObject(it) }.forEach { agent ->
            val box = column(padding = 14).apply { background = shape(surface, 18) }
            body.addView(box, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = dp(8) })
            label(box, agentName(agent.getString("agent")), 15f, ink, true)
            val time = if (agent.isNull("average_seconds")) "" else " · ${agent.getDouble("average_seconds").toInt()} s on average"
            label(box, "${agent.getInt("runs")} runs · ${agent.getInt("succeeded")} finished · ${agent.getInt("failed")} failed · ${agent.getInt("stopped")} stopped$time", 13f, ink)
            label(box, "Tokens: ${amount(agent, "input_tokens")} in, ${amount(agent, "output_tokens")} out", 13f, muted)
            if (!agent.isNull("cost_usd")) label(box, "Worth about $%.2f at API prices; not a bill".format(agent.getDouble("cost_usd")), 13f, muted)
            if (agent.getInt("accepted") + agent.getInt("sent_back") > 0)
                label(box, "You accepted ${agent.getInt("accepted")} results and sent back ${agent.getInt("sent_back")}", 13f, muted)
        }
        val trust = found.getJSONArray("trust")
        if (trust.length() > 0) { gap(body, 12); label(body, "Results that wait for you", 17f, ink, true); gap(body, 4) }
        (0 until trust.length()).map { trust.getJSONObject(it) }.forEach { row ->
            val who = "${row.getString("title")} · ${agentName(row.getString("agent"))}"
            if (row.getBoolean("trusted")) {
                label(body, "$who: finishes without asking", 14f, ink); gap(body, 4)
                button(body, "Ask me again") {
                    val request = JSONObject().put("label", row.getString("label")).put("agent", row.getString("agent")).put("trusted", false)
                    boardLoad({ it.call("POST", "/api/v1/agents/trust", request.toString()) }) { showStatus("Results of this kind wait for you again."); renderAgents(body, it) }
                }
            } else label(body, "$who: asks you. ${row.getInt("accepted_in_a_row")} of ${row.getInt("needed")} accepted in a row", 14f, ink)
            gap(body, 8)
        }
    }
    private fun fieldName(name: String) = name.replace('_', ' ').replaceFirstChar { it.uppercase() }
    private fun renderCard(body: LinearLayout, card: JSONObject) {
        body.removeAllViews()
        val id = card.getString("card_id"); val version = card.getInt("version"); val status = card.getString("status")
        label(body, card.getString("title"), 19f, ink, true).setTextIsSelectable(true)
        gap(body, 4)
        val column = CardBoard.column(status)?.title ?: status
        val source = CardBoard.sourceName(card.optJSONObject("source")?.optString("kind"))
        label(body, listOf(card.getString("label"), column, source).filter { it.isNotEmpty() }.joinToString(" · "), 13f, muted)
        card.text("agent").takeIf { it.isNotEmpty() }?.let { label(body, "Agent: $it", 13f, muted) }
        card.text("due").takeIf { it.isNotEmpty() }?.let { label(body, "Due $it", 13f, muted) }
        val fields = card.optJSONObject("fields") ?: JSONObject()
        if (fields.length() > 0) {
            gap(body, 12)
            fields.keys().forEach { name ->
                val value = fields.opt(name)
                val text = if (value is JSONArray) (0 until value.length()).joinToString(", ") { value.optString(it) } else value?.toString().orEmpty()
                label(body, fieldName(name), 12f, muted); label(body, text.ifEmpty { "—" }, 14f, ink).setTextIsSelectable(true); gap(body, 6)
            }
        }
        fun change(payload: JSONObject, done: String) {
            payload.put("expected_version", version)
            boardLoad({ it.call("PATCH", "/api/v1/cards/$id", payload.toString()) }, failed = { failure ->
                if (failure is ApiFailure && failure.status == 409) boardLoad({ it.call("GET", "/api/v1/cards/$id") }) { renderCard(body, it) }
                else renderCard(body, card)
            }) { updated -> showStatus(done); renderCard(body, updated) }
        }
        gap(body, 12)
        val assign = toggle(body, "Assign to agent", card.optBoolean("assign_to_agent"))
        assign.contentDescription = "Assign to agent. Only ticked cards are picked up by an agent."
        assign.setOnCheckedChangeListener { _, on ->
            change(JSONObject().put("assign_to_agent", on), if (on) "Ticked for an agent." else "Unticked: this card is yours.")
        }
        gap(body, 8)
        if (status != "backlog") { button(body, "Move to backlog") { change(JSONObject().put("status", "backlog"), "Moved to the backlog.") }; gap(body, 8) }
        if (status != "done") button(body, "Mark done", true) { change(JSONObject().put("status", "done"), "Marked done.") }
        card.text("result").takeIf { it.isNotEmpty() }?.let {
            gap(body, 16); label(body, "Result", 17f, ink, true); gap(body, 4)
            label(body, it, 14f, ink).setTextIsSelectable(true)
            gap(body, 8)
            button(body, "Copy") { copy(it) }; gap(body, 8)
            button(body, "Share…") {
                startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, it), "Share"))
            }
            if (status == "review") {
                gap(body, 16)
                val note = field(body, "What should change?").apply { inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES or InputType.TYPE_TEXT_FLAG_MULTI_LINE }
                gap(body, 8)
                button(body, "Ask for changes") {
                    val words = note.text.toString().trim()
                    if (words.isEmpty()) showStatus("Write what should change first.") else sendBack(body, id, words)
                }
            }
        }
        val history = card.optJSONArray("history") ?: JSONArray()
        if (history.length() > 0) {
            gap(body, 16); label(body, "History", 17f, ink, true); gap(body, 4)
            (0 until history.length()).map { history.getJSONObject(it) }.forEach { entry ->
                label(body, "${timeAgo(stamp(entry.optString("at")))} · ${entry.optString("by")}", 12f, muted)
                label(body, entry.optString("text"), 14f, ink); gap(body, 6)
            }
        }
        gap(body, 16)
    }
    /** Denies the card's result with a note and ticks the card again, so the agent's next run reads the note. */
    private fun sendBack(body: LinearLayout, id: String, note: String) {
        boardLoad({ client ->
            var after = 0L; var decision: String? = null
            for (page in 1..20) {
                val found = client.call("GET", "/api/v1/decisions?after=$after&limit=50").getJSONArray("decisions")
                val rows = (0 until found.length()).map { found.getJSONObject(it) }
                decision = rows.firstOrNull { it.optString("kind") == "accept_result" && it.text("card_id") == id }?.getString("decision_id")
                if (decision != null || rows.size < 50) break
                after = rows.last().getLong("seq")
            }
            Decisions.answer(client, decision ?: error("This result was already answered."), false, !Decisions.locked(this), note)
            val card = client.call("GET", "/api/v1/cards/$id")
            client.call("PATCH", "/api/v1/cards/$id", JSONObject().put("expected_version", card.getInt("version")).put("assign_to_agent", true).toString())
        }) { updated -> showStatus("Sent back. The agent will try again."); renderCard(body, updated) }
    }
    private fun showAddCard() {
        boardLoad({ it.call("GET", "/api/v1/labels").getJSONArray("labels") }) { array ->
            val labels = (0 until array.length()).map { array.getJSONObject(it) }
            if (labels.isEmpty()) { showStatus("This computer has no labels for cards."); return@boardLoad }
            val scroller = ScrollView(this); val body = column(scroller, 20)
            val title = field(body, "What needs doing?").apply { inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES }
            gap(body, 12); label(body, "Label", 13f, muted)
            var chosen = labels.firstOrNull { it.optString("label") == "task" } ?: labels.first()
            val about = label(body, "", 12f, muted)
            val fieldsBox = column(body)
            gap(body, 8)
            val assign = toggle(body, "Assign to agent")
            val due = field(body, "Due · YYYY-MM-DD (optional)", single = true).apply { inputType = InputType.TYPE_CLASS_DATETIME or InputType.TYPE_DATETIME_VARIATION_DATE }
            // Each field's value as it will be sent: a String, or a list for list fields.
            val readers = mutableMapOf<String, () -> Any?>()
            fun drawLabel() {
                about.text = chosen.optString("description")
                val assignee = chosen.optString("assignee")
                assign.isChecked = CardBoard.assignByDefault(assignee); assign.isEnabled = CardBoard.canAssign(assignee)
                assign.alpha = if (assign.isEnabled) 1f else .5f
                fieldsBox.removeAllViews(); readers.clear()
                val fields = chosen.optJSONArray("fields") ?: JSONArray()
                (0 until fields.length()).map { fields.getJSONObject(it) }.forEach { spec ->
                    val name = spec.getString("name"); val kind = spec.optString("type")
                    gap(fieldsBox, 10)
                    label(fieldsBox, spec.optString("title").ifEmpty { fieldName(name) } + if (spec.optBoolean("required")) " · required" else "", 13f, muted)
                    val choices = spec.optJSONArray("choices")?.let { c -> (0 until c.length()).map { c.getString(it) } }.orEmpty()
                    when {
                        kind == "list" && choices.isNotEmpty() -> {
                            // A computer can offer a hundred skills: a long list stays folded until it is asked for.
                            val list = column(fieldsBox)
                            val boxes = choices.map { choice -> CheckBox(this).apply {
                                text = choice; setTextColor(ink); buttonTintList = android.content.res.ColorStateList.valueOf(accent)
                                list.addView(this, LinearLayout.LayoutParams(-1, -2))
                            } }
                            if (choices.size > 12) {
                                list.visibility = View.GONE
                                val filter = field(fieldsBox, "Search ${choices.size} choices", single = true)
                                fieldsBox.removeView(filter); fieldsBox.addView(filter, fieldsBox.indexOfChild(list))
                                filter.addTextChangedListener(object : android.text.TextWatcher {
                                    override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                                    override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
                                    override fun afterTextChanged(s: android.text.Editable?) {
                                        val words = s.toString().trim(); list.visibility = View.VISIBLE
                                        boxes.forEach { it.visibility = if (it.isChecked || (words.isNotEmpty() && it.text.contains(words, true))) View.VISIBLE else View.GONE }
                                    }
                                })
                            }
                            readers[name] = { boxes.filter { it.isChecked }.map { it.text.toString() } }
                        }
                        kind == "list" -> { val input = field(fieldsBox, "Comma-separated"); readers[name] = { CardBoard.splitList(input.text.toString()) } }
                        kind == "date" -> { val input = field(fieldsBox, "YYYY-MM-DD", single = true); readers[name] = { input.text.toString().trim() } }
                        else -> { val input = field(fieldsBox, ""); readers[name] = { input.text.toString().trim() } }
                    }
                }
            }
            choiceRow(body, labels.map { it.getString("label") to it.optString("title").ifEmpty { it.getString("label") } }, chosen.getString("label")) { key ->
                chosen = labels.first { it.getString("label") == key }; drawLabel()
            }
            // The chips belong under "Label": move the strip above the description.
            body.getChildAt(body.childCount - 1).let { strip -> body.removeView(strip); body.addView(strip, body.indexOfChild(about)) }
            drawLabel()
            gap(body, 12)
            // One key per card: a retry of the same card after a lost reply returns the same card, never a second one.
            var key = java.util.UUID.randomUUID().toString(); var sent = ""
            lateinit var page: android.app.Dialog
            button(body, "Add card", true) {
                val name = title.text.toString().trim()
                if (name.isEmpty()) { showStatus("Give the card a title."); return@button }
                val day = due.text.toString().trim()
                if (!CardBoard.validDay(day)) { showStatus("Write the due date as YYYY-MM-DD."); return@button }
                val values = JSONObject()
                val specs = chosen.optJSONArray("fields") ?: JSONArray()
                for (i in 0 until specs.length()) {
                    val spec = specs.getJSONObject(i); val field = spec.getString("name")
                    val value = readers[field]?.invoke()
                    val empty = value == null || (value is String && value.isEmpty()) || (value is List<*> && value.isEmpty())
                    if (empty) { if (spec.optBoolean("required")) { showStatus("Fill in ${spec.optString("title").ifEmpty { fieldName(field) }}."); return@button }; continue }
                    if (spec.optString("type") == "date" && !CardBoard.validDay(value as String)) { showStatus("Write ${spec.optString("title")} as YYYY-MM-DD."); return@button }
                    values.put(field, if (value is List<*>) JSONArray(value) else value)
                }
                val payload = JSONObject().put("title", name).put("label", chosen.getString("label"))
                    .put("assign_to_agent", assign.isChecked && assign.isEnabled).put("fields", values)
                if (day.isNotEmpty()) payload.put("due", day)
                if (payload.toString() != sent) { key = java.util.UUID.randomUUID().toString(); sent = payload.toString() }
                val request = JSONObject(sent).put("submission_key", key)
                boardLoad({ it.call("POST", "/api/v1/cards", request.toString()) }) { created ->
                    showStatus("Added: ${created.optString("title")}"); page.dismiss()
                }
            }
            page = boardPage("Add card", scroller) { refreshBoard() }
        }
    }
    /** What the agent can use in the current chat: built-in tools, MCP servers with their tools, and skills. */
    // --- Ataria: Today board, todos and digest from the computer's Ataria engine, through the gateway. ---
    private fun checkAtaria() {
        val origin = store; val ticket = epoch
        atariaEnabled = false; if (::todayButton.isInitialized) todayButton.visibility = View.GONE
        executor.execute {
            val enabled = try { api(origin).call("GET", "/api/v1/ataria").optBoolean("enabled") } catch (_: Exception) { false }
            ui(ticket) { atariaEnabled = enabled; todayButton.visibility = if (enabled) View.VISIBLE else View.GONE }
        }
    }
    private fun showToday() {
        if (!connected || !store.isPaired()) { showStatus("Connect a computer to see its Today board."); return }
        val origin = store; val name = selectedComputer?.name ?: "the computer"
        background("Loading today from $name…") { ticket ->
            val board = api(origin).call("GET", "/api/v1/ataria/today")
            ui(ticket) { renderToday(board, origin) }
        }
    }
    /** The full dashboard (digest, work, finance, kids, growth, month) opens in the browser with a one-time link. */
    private fun openDashboard(origin: ClientStore) {
        background("Opening the dashboard…") { ticket ->
            val path = api(origin).call("POST", "/api/v1/ataria/link", "{}").getString("path")
            check(path.startsWith("/ataria/open?code=")) { "The computer did not return a dashboard link." }
            val url = origin.gateway.trimEnd('/') + path
            ui(ticket) {
                try { startActivity(Intent(Intent.ACTION_VIEW, android.net.Uri.parse(url))) }
                catch (_: android.content.ActivityNotFoundException) { showStatus("No browser is installed to open the dashboard.") }
            }
        }
    }
    private fun atariaEntry(value: JSONObject) = AtariaBoard.Entry(value.getString("uid"), value.getString("kind"),
        value.getString("priority"), value.getString("group"), value.getString("title"), value.text("short_title").ifEmpty { null },
        value.text("parent").ifEmpty { null }, value.optBoolean("done"), value.text("lane"), value.text("due").ifEmpty { null })
    private fun renderToday(board: JSONObject, origin: ClientStore) {
        val scroller = ScrollView(this); val body = column(scroller, 20)
        val raw = board.optJSONArray("items") ?: JSONArray()
        val values = (0 until raw.length()).map { raw.getJSONObject(it) }
        val byKey = values.associateBy { it.getString("kind") + ":" + it.getString("uid") }
        val counts = board.optJSONObject("counts")?.let { c -> c.keys().asSequence().associateWith { c.optInt(it) } }.orEmpty()
        board.text("summary").takeIf { it.isNotEmpty() }?.let { label(body, it, 14f, ink) }
        AtariaBoard.countsLine(counts).takeIf { it.isNotEmpty() }?.let { gap(body, 4); label(body, it, 12f, muted) }
        gap(body, 8); button(body, "Open the full dashboard") { openDashboard(origin) }
        val groups = AtariaBoard.sections(values.map { atariaEntry(it) })
        if (groups.isEmpty()) { gap(body); label(body, "Nothing on the board yet.", 14f, muted) }
        groups.forEach { group ->
            val rows = column()
            val done = group.section() == AtariaBoard.Section.DONE
            gap(body, 16)
            label(body, "${group.section().title} · ${group.rows().size}" + if (done) "  ›" else "", 17f, ink, true).apply {
                if (done) { isClickable = true; setOnClickListener { rows.visibility = if (rows.visibility == View.GONE) View.VISIBLE else View.GONE } }
            }
            gap(body, 4)
            body.addView(rows, LinearLayout.LayoutParams(-1, -2))
            if (done) rows.visibility = View.GONE
            group.rows().forEach { row ->
                val item = byKey[row.entry().kind() + ":" + row.entry().uid()] ?: return@forEach
                val action = row.action()?.let { byKey["todo:" + it.uid()] }
                val box = column(padding = 12).apply { background = shape(surface, 16) }
                atariaLine(box, item, action, row.entry().done() || (row.action()?.done() == true), origin, 15f)
                row.children().forEach { child ->
                    byKey["todo:" + child.uid()]?.let { atariaLine(box, it, null, child.done(), origin, 13f, indent = true) }
                }
                rows.addView(box, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = dp(8) })
            }
        }
        gap(body); label(body, "Tick to mark done on ${selectedComputer?.name.orEmpty()}. Tap a line for details.", 12f, muted)
        openOverlay("Today · " + board.text("date"), scroller)
    }
    /** One tickable line; tapping the text shows why, the next step and links. */
    private fun atariaLine(parent: LinearLayout, value: JSONObject, action: JSONObject?, done: Boolean, origin: ClientStore,
                           size: Float, indent: Boolean = false) {
        val line = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.TOP }
        if (indent) line.setPadding(dp(28), dp(6), 0, 0)
        parent.addView(line, LinearLayout.LayoutParams(-1, -2))
        val uid = value.getString("uid")
        val title = value.text("short_title").ifEmpty { value.getString("title") }
        val text = column()
        val head = label(text, title, size, ink, !indent)
        fun strike(on: Boolean) { head.paintFlags = if (on) head.paintFlags or android.graphics.Paint.STRIKE_THRU_TEXT_FLAG
            else head.paintFlags and android.graphics.Paint.STRIKE_THRU_TEXT_FLAG.inv(); head.alpha = if (on) .55f else 1f }
        val check = CheckBox(this).apply { isChecked = done; buttonTintList = android.content.res.ColorStateList.valueOf(accent)
            contentDescription = "Done: $title" }
        line.addView(check, LinearLayout.LayoutParams(-2, -2))
        line.addView(text, LinearLayout.LayoutParams(0, -2, 1f))
        strike(done)
        val meta = listOf(value.text("lane"), value.text("priority").takeIf { it != "P3" && it != "OK" }.orEmpty(),
            value.text("due").takeIf { it.isNotEmpty() }?.let { "due $it" }.orEmpty(), value.text("owner")).filter { it.isNotEmpty() }
        if (meta.isNotEmpty()) label(text, meta.joinToString(" · "), 12f, muted)
        action?.let { label(text, "→ " + it.text("short_title").ifEmpty { it.getString("title") }, 13f, accent) }
        val details = column().apply { visibility = View.GONE }
        text.addView(details, LinearLayout.LayoutParams(-1, -2))
        if (title != value.getString("title")) label(details, value.getString("title"), 13f, ink)
        value.text("why").takeIf { it.isNotEmpty() }?.let { gap(details, 4); label(details, it, 13f, muted) }
        value.text("next").takeIf { it.isNotEmpty() }?.let { gap(details, 4); label(details, "Next: $it", 13f, ink) }
        val links = value.optJSONArray("links") ?: JSONArray()
        (0 until links.length()).map { links.getJSONObject(it) }.forEach { link ->
            label(details, "↗ " + link.text("title").ifEmpty { "Open" }, 13f, accent).apply {
                minHeight = dp(36); gravity = Gravity.CENTER_VERTICAL
                setOnClickListener { try { startActivity(Intent(Intent.ACTION_VIEW, android.net.Uri.parse(link.getString("url")))) }
                    catch (_: Exception) { showStatus("No app can open that link.") } }
            }
        }
        text.isClickable = true
        text.setOnClickListener { details.visibility = if (details.visibility == View.GONE) View.VISIBLE else View.GONE }
        var reverting = false
        check.setOnCheckedChangeListener { box, checked ->
            if (reverting) return@setOnCheckedChangeListener
            strike(checked)
            val ticket = epoch
            val payload = JSONObject().put("done", JSONArray(if (checked) listOf(uid) else emptyList<String>()))
                .put("undone", JSONArray(if (checked) emptyList<String>() else listOf(uid)))
            executor.execute {
                try {
                    api(origin).call("POST", "/api/v1/ataria/done", payload.toString())
                    ui(ticket) { showStatus(if (checked) "Marked done: $title" else "Marked not done: $title") }
                } catch (failure: Exception) {
                    ui(ticket) {
                        reverting = true; box.isChecked = !checked; reverting = false; strike(!checked)
                        showStatus(if (failure is java.io.IOException) "Couldn't reach the computer; the tick was not saved." else "The tick was not saved.")
                    }
                }
            }
        }
    }
    private fun showTools() {
        val chat = store.conversation; val choice = selection()
        val projectId = chat?.optString("project_id")?.ifEmpty { null } ?: choice?.first
        val profileName = chat?.optString("execution_profile")?.ifEmpty { null } ?: choice?.third
        if (!connected || projectId == null || profileName == null) { showStatus("Connect a computer and choose a workspace first."); return }
        val agent = chat?.optString("provider")?.ifEmpty { null } ?: choice?.second.orEmpty()
        val folder = chat?.text("working_directory").orEmpty(); val origin = store; val name = selectedComputer?.name ?: "the computer"
        background("Asking $name which tools it has…") { ticket ->
            val catalog = api(origin).call("GET", "/api/v1/tools?project_id=${enc(projectId)}&execution_profile=${enc(profileName)}&working_directory=${enc(folder)}&provider=${enc(agent)}")
            ui(ticket) { renderTools(catalog, name) }
        }
    }
    private fun renderTools(catalog: JSONObject, computer: String) {
        val scroller = ScrollView(this); val body = column(scroller, 20)
        val profileName = catalog.optString("execution_profile")
        label(body, when (catalog.optString("source")) {
            "probe" -> "Live from Claude Code on $computer."
            "cached" -> "From the last check on $computer."
            else -> "Fixed for the $profileName profile."
        }, 13f, muted)
        catalog.text("reason").takeIf { it.isNotEmpty() }?.let { gap(body, 6); label(body, it, 13f, muted) }
        fun list(key: String) = catalog.optJSONArray(key)?.let { array -> (0 until array.length()).map { array.getJSONObject(it) } }.orEmpty()
        val tools = list("tools"); val servers = list("mcp_servers"); val skills = list("skills")
        fun section(title: String) { gap(body, 14); label(body, title, 17f, ink, true); gap(body, 4) }
        fun entry(parent: LinearLayout, name: String, detail: String) {
            label(parent, name, 14f, ink, true).setPadding(0, dp(6), 0, 0)
            if (detail.isNotEmpty()) label(parent, detail, 12f, muted)
        }
        val builtins = tools.filter { it.optString("kind") == "builtin" }
        if (builtins.isNotEmpty()) { section("Built-in tools · ${builtins.size}"); builtins.forEach { entry(body, it.getString("name"), it.text("description")) } }
        if (servers.isNotEmpty()) {
            section("MCP servers · ${servers.size}")
            servers.forEach { server ->
                val box = card(body)
                val status = server.optString("status")
                val color = when (status) { "connected" -> Color.rgb(140, 230, 170); "failed" -> Color.rgb(255, 150, 140); else -> muted }
                label(box, "●  ${server.getString("name")}", 15f, ink, true).setTextColor(color)
                label(box, "$status · ${server.optInt("tools")} tools", 12f, muted)
                tools.filter { it.optString("kind") == "mcp" && it.text("server") == server.getString("name") }
                    .forEach { entry(box, it.getString("name").substringAfterLast("__"), it.text("description")) }
            }
        }
        if (skills.isNotEmpty()) { section("Skills & commands · ${skills.size}"); skills.forEach { entry(body, "/" + it.getString("name"), it.text("description")) } }
        if (tools.isEmpty() && servers.isEmpty() && skills.isEmpty()) { gap(body); label(body, "No tools reported for this chat.", 14f, muted) }
        openOverlay("Tools · $profileName", scroller)
    }
    /** [restart] answers a session_unavailable refusal: "recap" or "fresh" starts a new agent session in the same chat. */
    private var heldRestart: String? = null
    private var interruptedTasks = emptyList<String>()
    private fun interruptedLine(tasks: List<JSONObject>): String {
        val words = tasks.firstOrNull()?.text("instruction").orEmpty()
        val folder = tasks.firstOrNull()?.text("folder").orEmpty().ifEmpty { "that folder" }
        return (if (tasks.size > 1) "${tasks.size} tasks stopped midway, the first in $folder." else "A task in $folder stopped midway" +
            (if (words.isEmpty()) "." else ": “${words.take(120)}”.")) +
            " Check what it changed, then say checked to send your message."
    }
    /** [release] names interrupted tasks the owner has just checked, so their folder takes work again before this is sent. */
    private fun submit(restart: String? = null, release: List<String> = emptyList()) {
        if (busy) { showStatus("Wait for the current request to finish."); reviewPending = true; return }
        val origin = store; val submission = guard; val destination = selectedComputer?.name ?: "computer"
        val registered = projects.getOrNull(project.selectedItemPosition - 1); val enabled = capabilities.getOrNull(provider.selectedItemPosition - 1)
        val selectedProfile = if (profile.selectedItemPosition > 0) profile.selectedItem.toString() else null
        val text = transcript.text.toString().trim()
        if (submission.pending() == null && (!connected || registered == null || enabled == null || selectedProfile == null || text.length !in 1..8000)) {
            reviewPending = true
            val reason = when {
                !connected -> "I'm not connected to ${destination} right now. Say Chintu, connect me to ${destination}."
                registered == null -> "Choose a workspace in Settings first."
                enabled == null -> "Choose an agent in Settings first."
                selectedProfile == null -> "Choose a permission profile in Settings first."
                else -> "That instruction is too long to send."
            }
            respond(reason); return
        }
        // A reserved Chintu command can never be submitted via the task button or automatic sending.
        if (submission.pending() == null && VoiceCommand.parse(text).kind() != VoiceCommand.Kind.TASK) { onUtterance(text); return }
        val choice = selection()
        // An answer to "continue or start new?" asked on open: sending carries on with the current chat.
        if (resumeQuestion == ResumeAnswer.Question.CONTINUE_OR_NEW && heldInstruction == null) {
            gapConfirmedFor = origin.conversation?.optString("conversation_id"); resumeQuestion = null; renderQuestion()
        }
        val current = origin.conversation
        if (restart == null && submission.pending() == null && current != null && current.optBoolean("created") && choice != null && sameChoice(current, choice)) {
            val id = current.optString("conversation_id")
            if (ConversationPolicy.askBeforeSend(id, activeAt(current), System.currentTimeMillis(), gapConfirmedFor == id)) {
                setTranscript(""); origin.draft = ""
                ask(ResumeAnswer.Question.CONTINUE_OR_NEW, "It's been a while since ${current.text("title").ifEmpty { "this chat" }}. Continue it, or start a new chat?", text)
                return
            }
        }
        speech.cancelRecognition(); handler.removeCallbacks(listenAgain); origin.draft = text
        background("Sending to $destination…") { ticket ->
            release.forEach { id ->
                try { api(origin).call("POST", "/api/v1/tasks/$id/release") } catch (e: ApiFailure) { if (e.status != 404) throw e }
            }
            // Every instruction is a turn of the current conversation, so the agent resumes the same session.
            val request = submission.prepare { key ->
                val chat = ensureConversation(origin, choice ?: error("Choose a workspace, agent and permission profile in Settings first."))
                JSONObject().put("submission_key", key)
                    .put("project_id", registered!!.getString("project_id")).put("provider", enabled!!.getString("provider"))
                    .put("execution_profile", selectedProfile).put("instruction", text)
                    .put("conversation_id", chat.getString("conversation_id")).apply { restart?.let { put("restart", it) } }.toString() }
            val response = try { api(origin).call("POST", "/api/v1/tasks", request) } catch (e: ApiFailure) {
                if (e.status in listOf(400, 413, 422, 501)) submission.rejected()
                if (e.status == 409 && e.code == "workspace_interrupted") {
                    // Nothing runs where a task stopped midway until the owner has looked: hold the words and ask.
                    submission.rejected()
                    val found = e.details.optJSONArray("tasks")?.let { list -> (0 until list.length()).map { list.getJSONObject(it) } }.orEmpty()
                    ui(ticket) {
                        if (transcript.text.toString().trim() == text) setTranscript("")
                        origin.draft = transcript.text.toString()
                        heldRestart = restart; interruptedTasks = found.map { it.getString("task_id") }
                        ask(ResumeAnswer.Question.CHECK_INTERRUPTED, interruptedLine(found), text)
                    }
                    return@background
                }
                if (e.status == 409 && e.code == "session_in_use") {
                    // Nothing was sent: the words stay in the box until the terminal lets go of the session.
                    submission.rejected(); error(e.serverMessage)
                }
                if (e.status == 409 && e.code == "session_unavailable") {
                    // The chat's agent session can't be resumed: hold the words and ask how to start the next session.
                    submission.rejected()
                    val reason = e.details.optString("reason")
                    ui(ticket) {
                        if (transcript.text.toString().trim() == text) setTranscript("")
                        origin.draft = transcript.text.toString()
                        ask(ResumeAnswer.Question.RECAP_OR_FRESH, sessionLine(reason), text)
                    }
                    return@background
                }
                if (e.status == 404 || (e.status == 409 && "start a new one" in e.serverMessage)) {
                    // The chat is gone, archived or no longer matches: the next send starts a new one.
                    submission.rejected(); origin.conversation = null
                    error(e.serverMessage.ifBlank { "That chat can't take new messages." } + " Send it again to start a new chat.")
                }
                throw e
            }
            val accepted = response.getJSONObject("task"); validateAccepted(accepted, JSONObject(request))
            check(response.get("replayed") is Boolean) { "The receipt is incomplete. Retry the saved instruction." }
            submission.accepted(accepted.getString("task_id"))
            ui(ticket) {
                replaceTasks(listOf(accepted) + tasks.filter { it.getString("task_id") != accepted.getString("task_id") })
                task.setSelection(1)
                if (transcript.text.toString().trim() == JSONObject(request).getString("instruction")) setTranscript("")
                origin.draft = transcript.text.toString(); reviewPending = origin.draft.isNotBlank(); showTask(accepted)
                if (!reviewPending && !chatOpen) dismissSheet()
                activityStore().record(accepted); updateActivityBadge()
                origin.conversation?.let { chat ->
                    if (chat.text("title").isEmpty()) chat.put("title", shortTitle(text))
                    chat.put("active_at", System.currentTimeMillis()); origin.conversation = chat
                    gapConfirmedFor = chat.optString("conversation_id")
                }
                if (chatTurns.any { it.text("conversation_id") != accepted.text("conversation_id") }) { chatTurns.clear(); chatEvents.clear(); chatExpanded.clear() }
                chatTurns.removeAll { it.getString("task_id") == accepted.getString("task_id") }; chatTurns.add(accepted); renderChat()
                showStatus(if (quiet.isChecked) "Queued on $destination. The result will appear in Activity."
                    else "Instruction accepted by $destination${if (response.getBoolean("replayed")) " (existing task)" else ""}.")
                working = true; workingInstruction = text; setPhase(VoicePhase.THINKING)
                lastUpdateSpokenAt = System.currentTimeMillis(); lastProgressAt = lastUpdateSpokenAt; lastSpokenUpdate = ""
                if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED &&
                    !preferences.getBoolean("notifications_asked", false)) {
                    preferences.edit().putBoolean("notifications_asked", true).apply()
                    requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 4)
                }
                polling = true; handler.removeCallbacks(poll); if (foreground) handler.post(poll)
            }
        }
    }
    private fun validateAccepted(value: JSONObject, submitted: JSONObject) {
        val id = value.getString("task_id")
        check(java.util.UUID.fromString(id).toString().equals(id, ignoreCase = true)) { "Invalid task receipt; saved instruction retained." }
        for (field in listOf("provider", "project_id", "execution_profile")) check(value.getString(field) == submitted.getString(field)) { "The receipt doesn't match; saved instruction retained." }
        check(value.text("conversation_id") == submitted.text("conversation_id")) { "The receipt names another chat; saved instruction retained." }
        check(value.getString("state") in setOf("queued", "running", "waiting_for_input", "cancelling", "succeeded", "failed", "cancelled", "interrupted"))
        val version = value.get("task_version")
        check((version is Int || version is Long) && (version as Number).toLong() >= 1)
        check(value.getString("instruction").isNotBlank() && value.has("result") && value.has("pending_input"))
    }
    private fun readTask() {
        val id = selectedTask()?.getString("task_id") ?: run { showStatus("Choose a task first."); return }
        val origin = store
        background("Reading the task…") { ticket ->
            val value = api(origin).call("GET", "/api/v1/tasks/$id")
            ui(ticket) { if (selectedTask()?.optString("task_id") == id) { showTask(value); showConversation() } }
        }
    }
    private fun showTask(value: JSONObject) {
        val result = value.optJSONObject("result"); lastReply = result?.optString("speech_text").orEmpty()
        output.text = "${value.getString("provider")} · ${value.getString("state")}\n" +
            (result?.optString("summary") ?: value.optJSONObject("pending_input")?.optString("question") ?: "Your computer is working on it.")
    }
    private fun pollEvents() {
        if (busy) { if (foreground && polling) { handler.removeCallbacks(poll); handler.postDelayed(poll, 1000) }; return }
        lastPollAt = System.currentTimeMillis()
        val origin = store; val eventCursor = cursor; val selectedId = selectedTask()?.getString("task_id"); val speakNew = repliesAllowed()
        val watched = chatTurns.map { it.getString("task_id") }.toSet()
        background { ticket ->
            try {
                val client = api(origin)
                val page = client.call("GET", "/api/v1/events?after=${eventCursor.get()}&limit=100")
                val events = page.getJSONArray("events"); val messages = mutableListOf<String>(); val live = eventCursor.canSpeak(); var changed = false
                val progressLines = mutableListOf<Pair<String, String>>(); var finished = false
                val finishedIds = mutableSetOf<String>(); var suggested = emptyList<AppAction>()
                val chatChanged = linkedSetOf<String>(); val chatLines = mutableListOf<JSONObject>()
                for (i in 0 until events.length()) {
                    val event = events.getJSONObject(i)
                    if (!eventCursor.accept(event.getLong("event_id"))) continue
                    if (event.getString("task_id") in watched) {
                        // Text streams straight into the chat; only state changes need a fresh snapshot.
                        if (event.getString("kind") in listOf("progress", "output", "output_delta")) chatLines.add(event)
                        else chatChanged.add(event.getString("task_id"))
                    }
                    if (event.getString("kind") in listOf("completed", "failed", "cancelled", "interrupted")) finishedIds.add(event.getString("task_id"))
                    if (event.getString("task_id") == selectedId) {
                        changed = true
                        val kind = event.getString("kind")
                        if (kind in listOf("progress", "output")) progressLines.add(kind to event.getJSONObject("payload").optString("text"))
                        if (kind in listOf("completed", "failed", "cancelled", "interrupted")) {
                            finished = true
                            // Live only: replayed history never acts on the app.
                            if (live && kind == "completed") suggested = appActions(event.getJSONObject("payload"))
                            if (live && speakNew) { val text = event.getJSONObject("payload").optString("speech_text"); if (text.isNotBlank()) messages.add(text) }
                        }
                    }
                }
                eventCursor.finishPage(page.getLong("next_cursor"), page.getBoolean("has_more")); origin.cursor = eventCursor.get()
                val snapshot = if (changed && selectedId != null) client.call("GET", "/api/v1/tasks/$selectedId") else null
                val chatSnapshots = chatChanged.filter { it != selectedId }.takeLast(5).map { client.call("GET", "/api/v1/tasks/$it") } +
                    listOfNotNull(snapshot?.takeIf { selectedId != null && selectedId in chatChanged })
                // Final outcomes of every task land in the on-phone activity log, whichever task is selected.
                val log = ActivityStore(this, origin.gateway)
                finishedIds.forEach { id -> try { log.record(client.call("GET", "/api/v1/tasks/$id")) } catch (_: Exception) { } }
                ui(ticket) {
                    if (finishedIds.isNotEmpty()) { updateActivityBadge(); if (sheet?.isShowing == true && activityList.parent != null) renderActivity() }
                    if (chatSnapshots.isNotEmpty() || chatLines.isNotEmpty()) {
                        chatLines.forEach { event ->
                            chatEvents.getOrPut(event.getString("task_id")) { ChatTranscript() }.add(event.getLong("event_id"),
                                event.getString("kind"), event.getJSONObject("payload").optString("text"))
                        }
                        chatSnapshots.forEach { fresh ->
                            val index = chatTurns.indexOfFirst { it.getString("task_id") == fresh.getString("task_id") }
                            if (index >= 0) chatTurns[index] = fresh
                            if (fresh.getString("state") !in activeStates) touchChat(fresh.text("conversation_id"))
                        }
                        renderChat()
                    }
                    if (selectedTask()?.optString("task_id") == selectedId) {
                        // Show the daemon's activity as it happens: "Reading: …", "Running: …", first words of output.
                        progressLines.lastOrNull { it.second.isNotBlank() }?.let { line ->
                            val friendly = conversational(line.first, line.second)?.replaceFirstChar { it.uppercase() } ?: line.second
                            showStatus(friendly.take(140)); avatar.phase = VoicePhase.THINKING
                        }
                        if (finished) { working = false; if (!speech.isListening && !speech.isSpeaking) setPhase(VoicePhase.IDLE)
                            if (boardEnabled) { handler.removeCallbacks(decisionPoll); handler.postDelayed(decisionPoll, 1500) } }
                        else maybeNarrate(progressLines)
                        snapshot?.let { showTask(it) }
                        if (foreground && polling && speakNew && repliesAllowed())
                            messages.lastOrNull()?.let { pendingReply = selectedId!! to it }
                        if (suggested.isNotEmpty()) { val actions = suggested; handler.postDelayed({ performAgentActions(actions, epoch) }, 1000) }
                    }
                    // With the push stream up, polling is only a safety net; without it, poll every second while a
                    // chat turn runs in front of the owner so its output still streams.
                    val streaming = chatOpen && chatTurns.any { it.getString("state") in activeStates }
                    if (foreground && polling) {
                        handler.removeCallbacks(poll)
                        handler.postDelayed(poll, when {
                            page.getBoolean("has_more") -> 100
                            streamLive -> 15_000
                            streaming -> 1000
                            else -> 3000
                        })
                    }
                }
            } catch (e: ApiFailure) {
                if (e.status == 410 && e.code == "cursor_expired") {
                    eventCursor.resync(e.details.getLong("resync_cursor")); origin.cursor = eventCursor.get()
                    val snapshot = loadTasks(api(origin)); ui(ticket) { replaceTasks(snapshot); if (foreground && polling) handler.post(poll) }
                } else { ui(ticket) { polling = false; connected = false; updateDestination() }; throw e }
            } catch (e: Exception) { ui(ticket) { polling = false; connected = false; updateDestination() }; throw e }
        }
    }
    override fun onStart() {
        super.onStart(); foreground = true
        TaskWatchService.stop(this)
        WakeWordService.onWake = { onWakeWord() }
        // The notification's Turn off changes the setting while the app is away; show the current value.
        val wakeEnabled = preferences.getBoolean(WakeWordService.PREF_ENABLED, false)
        if (::wakeWord.isInitialized && wakeWord.isChecked != wakeEnabled) wakeWord.isChecked = wakeEnabled
        if (preferences.getBoolean(WakeWordService.PREF_ENABLED, false) && !WakeWordService.running &&
            checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) WakeWordService.start(this)
        val wakeLaunchPending = wakeLaunch
        if (wakeLaunch) { wakeLaunch = false; greeted = true; handler.postDelayed({ onWakeWord() }, 700) }
        if (noteMode && !notePaused) { muteRecognizerTones(true); showStatus("Back to your note. Keep talking, or tap ✎ to finish."); handler.postDelayed({ if (noteMode && !notePaused && foreground && !inDialog && !busy && !speech.isListening) requestListen() }, 1500) }
        // A result that arrived while the app was away is spoken once, then forgotten.
        preferences.getString(TaskWatchService.PREF_ANNOUNCE, null)?.let { raw ->
            preferences.edit().remove(TaskWatchService.PREF_ANNOUNCE).apply()
            try {
                val value = JSONObject(raw); working = false
                val text = "${value.optString("computer")} finished. ${value.optString("speech")}"
                lastReply = value.optString("speech"); output.text = text
                handler.postDelayed({ if (foreground && repliesAllowed()) speak(text) }, 1200)
                greeted = true
            } catch (_: Exception) { }
        }
        setTranscript(store.draft); reviewPending = store.draft.isNotBlank()
        if (::audio.isInitialized) { audio.resume(); audioChanged() }
        if (!busy) selectedComputer?.let { if (store.isPaired()) connect(it, false) }
        if (!wakeLaunchPending) handler.postDelayed({ if (foreground) maybeAskOnOpen(spoken = false) }, 3000)
        if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED &&
            !preferences.getBoolean("audio_permission_asked", false)) {
            preferences.edit().putBoolean("audio_permission_asked", true).apply()
            requestPermissions(arrayOf(Manifest.permission.BLUETOOTH_CONNECT), 2)
        } else if (checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) != PackageManager.PERMISSION_GRANTED &&
            !preferences.getBoolean("location_asked", false)) {
            preferences.edit().putBoolean("location_asked", true).apply()
            requestPermissions(arrayOf(Manifest.permission.ACCESS_COARSE_LOCATION), 3)
        } else fetchCity()
        greetingLabel.text = greetingText()
        handler.removeCallbacks(rotateSuggestion); handler.postDelayed(rotateSuggestion, 7000)
        if (!greeted) {
            greeted = true
            // One spoken hello per launch, after TTS has had a moment to initialise.
            handler.postDelayed({
                if (foreground && speakingAllowed() && !busy && !noteMode && !speech.isListening && !speech.isSpeaking && !inDialog)
                    speech.speak(spokenGreeting(), language.text.toString())
            }, 2500)
        }
    }
    override fun onStop() {
        endLive("Live ended because you left the app.")
        WakeWordService.onWake = null; WakeWordService.hold(false)
        setShowWhenLocked(false); setTurnScreenOn(false)
        // Keep an in-flight task alive in a foreground service so its result is announced even if the app is away.
        if (working) guard.acceptedTaskId()?.let { id ->
            selectedComputer?.let { TaskWatchService.start(this, it.url, id, it.name, workingInstruction) }
        }
        foreground = false; polling = false; connected = false; epoch++; stopStream(); askedOnOpen = false
        waitingForRoute = false; pendingReply = null; handler.removeCallbacks(routeTimeout)
        handler.removeCallbacks(poll); handler.removeCallbacks(listenAgain); handler.removeCallbacks(rotateSuggestion)
        handler.removeCallbacks(decisionPoll)
        handsFree.isChecked = false; speech.pause(); audio.pause(); muteRecognizerTones(false)
        if (noteMode) showStatus("Your note is still open. Tap ✎ to finish it.")
        preferences.edit().putString("language", language.text.toString()).putBoolean("online", online.isChecked)
            .putBoolean("auto_speech", autoSpeech.isChecked).putBoolean("auto_send", autoSend.isChecked)
            .putBoolean("quiet", quiet.isChecked).apply()
        updateDestination(); super.onStop()
    }
    override fun onSaveInstanceState(state: Bundle) { state.putString("transcript", transcript.text.toString()); super.onSaveInstanceState(state) }
    override fun onDestroy() {
        epoch++; foreground = false; stopStream(); audioPicker?.dismiss(); dismissSheet(); speech.close(); audio.close(); executor.shutdownNow(); liveSender.shutdown(); handler.removeCallbacksAndMessages(null); super.onDestroy()
    }
}

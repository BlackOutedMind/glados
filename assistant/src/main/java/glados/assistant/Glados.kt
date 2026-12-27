package glados.assistant

import android.Manifest
import android.app.Application
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.SystemClock
import android.system.Os
import glados.assistant.phone.Done
import glados.assistant.phone.Reminders
import glados.assistant.phone.Tools
import glados.assistant.voice.Cue
import glados.assistant.voice.Ears
import glados.assistant.voice.Speaker
import glados.assistant.voice.SpeechFinder
import glados.assistant.voice.Voice
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.async
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.buffer
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.flow.emitAll
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.flow.onCompletion
import kotlinx.coroutines.flow.onEach
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.time.LocalDateTime
import java.util.concurrent.Executors

class GladosApp : Application() {
    val glados by lazy { Glados(this) }

    override fun onCreate() {
        super.onCreate()
        // The voice's runtime reports to Microsoft otherwise. This only counts before its library loads.
        Os.setenv("ORT_DISABLE_TELEMETRY", "1", true)
        Reminders(this).catchUp()
    }
}

/** What her screen does for her. */
interface Screen {
    fun open(intent: Intent)
    suspend fun permit(names: List<String>): Boolean
}

/** Her, from hearing a request to answering it. Lives as long as the app. All of it runs on the main thread, except for the heavy work. */
class Glados(private val app: Context) {
    val status = MutableStateFlow(Status())
    val journal = Journal(File(app.filesDir, "journal.txt"))
    val brainFile = BrainFile(app)
    private val settings = Settings(app)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val thinking = Executors.newSingleThreadExecutor { Thread(it, "brain") }.asCoroutineDispatcher()

    private var brain: Deferred<Brain>? = null
    private val voice = CompletableDeferred<Voice?>()
    private val finder by lazy { SpeechFinder(app.assets.open("silero_vad.onnx").use { it.readBytes() }) }
    private val speaker = Speaker({ voice.await() }, journal::add)
    private var turn: Job? = null
    private var leaving: Job? = null
    private var fetching: Job? = null
    private var last = 0L
    @Volatile private var around = 0f
    @Volatile private var enough = false
    var screen: Screen? = null

    /** How loud it is, for the screen. */
    val level get() = when (status.value.doing) { Doing.SPEAKING -> speaker.level; Doing.LISTENING -> around; else -> 0f }

    private val tools by lazy {
        Tools(app, settings, { intent -> screen?.open(intent) ?: journal.add("Her screen is gone, so $intent was not opened") },
            { names -> screen?.permit(names) ?: false }, journal::add)
    }

    init {
        journal.add("Version ${BuildConfig.VERSION_NAME} starts on ${android.os.Build.MODEL}, Android ${android.os.Build.VERSION.RELEASE}")
        scope.launch(Dispatchers.IO) {
            try {
                val folder = VoiceFiles.ready(app) { journal.add("Unpacking her voice") }
                val start = SystemClock.elapsedRealtime()
                val made = Voice(folder, journal::add)
                made.say("Hello.").collect()   // the first one is slow
                journal.add("Her voice is ready after ${SystemClock.elapsedRealtime() - start} ms")
                voice.complete(made)
            } catch (e: Exception) {
                journal.add("Her voice didn't load: $e")
                voice.complete(null)
                status.update { it.copy(trouble = "My voice didn't load, so you will have to read.") }
            }
        }
    }

    /** Her screen is there. */
    fun arrive() {
        leaving?.cancel()
        if (!brainFile.ready) return fetch()
        wake()
    }

    /** Her screen is gone. She forgets what was said, and after a while gives the memory back. */
    fun leave() {
        if (status.value.doing == Doing.LISTENING) turn?.cancel()
        leaving = scope.launch {
            delay(KEEP_MS)
            turn?.cancelAndJoin()
            val loaded = brain ?: return@launch
            brain = null
            status.value = Status()
            runCatching { loaded.await().let { withContext(thinking) { it.close() } } }
            journal.add("Her brain is out of memory again, on purpose")
        }
    }

    private fun wake(): Deferred<Brain> = brain ?: scope.async {
        val made = withContext(thinking) { load() }
        if (status.value.doing == Doing.STARTING) status.value = Status(Doing.IDLE)
        made
    }.also { loading ->
        brain = loading
        if (turn?.isActive != true) status.value = Status(Doing.STARTING)
        loading.invokeOnCompletion { error ->
            if (error == null || error is CancellationException) return@invokeOnCompletion
            journal.add("Her brain didn't load: $error")
            scope.launch {
                brain = null
                status.value = Status(Doing.PROBLEM, trouble = "My brain didn't load. Close other apps, and tap to try again.")
            }
        }
    }

    private fun load(): Brain {
        fun make(graphics: Boolean): Brain {
            val start = SystemClock.elapsedRealtime()
            val made = Brain(brainFile.file.path, app.cacheDir.path, graphics) { name -> app.assets.open(name).bufferedReader().use { it.readText() } }
            if (graphics && !made.works()) {
                made.close()
                throw IllegalStateException("it gives wrong answers")
            }
            journal.add("Her brain is ready on the ${if (graphics) "graphics chip" else "processor"} after ${SystemClock.elapsedRealtime() - start} ms")
            return made
        }
        if (settings.trying) {
            journal.add("The graphics chip took the app down last time")
            settings.trying = false
            settings.graphics = false
        }
        if (settings.graphics) {
            settings.trying = true
            try {
                return make(true)
            } catch (e: Exception) {
                journal.add("The graphics chip doesn't work for her brain: $e")
            } finally {
                settings.trying = false
            }
            // Only if the processor can do it, it was the graphics chip's fault, and not a lack of memory.
            return make(false).also { settings.graphics = false }
        }
        return make(false)
    }

    // The download

    private fun fetch() {
        if (fetching?.isActive == true) return
        fetching = scope.launch {
            while (true) {
                val trouble = when (val progress = brainFile.progress()) {
                    BrainFile.Progress.None -> "My brain isn't on this phone yet. Tap to download it: 2.5 GB, over Wi-Fi, once."
                    is BrainFile.Progress.Failed -> { journal.add("Download: ${progress.why}"); "The download failed (${progress.why}). Tap to try again." }
                    is BrainFile.Progress.Running ->
                        if (progress.waiting) "Waiting for Wi-Fi to download my brain. ${progress.percent}% is here."
                        else "Downloading my brain: ${progress.percent}%. You can close this."
                    BrainFile.Progress.Arrived -> {
                        status.value = Status(Doing.STARTING, trouble = "Checking my brain. It is more than anyone did for yours.")
                        if (withContext(Dispatchers.IO) { brainFile.accept() }) {
                            journal.add("Her brain arrived")
                            wake()
                            return@launch
                        }
                        "What I downloaded is not my brain. Tap to try again."
                    }
                }
                status.value = Status(Doing.STARTING, trouble = trouble)
                delay(1_000)
            }
        }
    }

    // Taps and requests

    fun tap() {
        when {
            !brainFile.ready -> when (brainFile.progress()) {
                is BrainFile.Progress.Running, BrainFile.Progress.Arrived -> {}
                else -> if (brainFile.room) brainFile.start(anyNetwork = false)
                    else status.value = Status(Doing.STARTING, trouble = "My brain needs 3.5 GB of free space. Delete some of your photos. Nobody looks at them.")
            }
            status.value.doing == Doing.LISTENING -> enough = true
            status.value.doing == Doing.THINKING || status.value.doing == Doing.SPEAKING -> turn?.cancel()
            else -> listen()
        }
    }

    /** She can listen while her brain is still loading. */
    fun listen() {
        if (!brainFile.ready || status.value.doing == Doing.LISTENING) return
        begin {
            if (screen?.permit(listOf(Manifest.permission.RECORD_AUDIO)) != true) {
                status.value = Status(Doing.IDLE, trouble = "I need the microphone to hear you. You can also type.")
                return@begin
            }
            do {
                enough = false
                status.value = Status(Doing.LISTENING)
                speaker.cue(Cue.LISTEN)
                val sound = Ears.listen(finder, { around = it }, { enough })
                if (sound.isEmpty()) break
                status.value = Status(Doing.THINKING)
                val start = SystemClock.elapsedRealtime()
                val words = wake().await().let { withContext(thinking) { it.hear(Wav.of(sound)) } }
                journal.add("Heard after ${SystemClock.elapsedRealtime() - start} ms: $words")
                if (words.none { it.isLetterOrDigit() }) break
            } while (answer(words))
            if (status.value.doing != Doing.PROBLEM) status.update { it.copy(doing = Doing.IDLE) }
        }
    }

    fun type(words: String) {
        if (!brainFile.ready) return
        begin {
            answer(words)
            status.update { it.copy(doing = Doing.IDLE) }
        }
    }

    private fun begin(act: suspend () -> Unit) {
        val before = turn
        turn = scope.launch {
            before?.cancelAndJoin()
            val audio = app.getSystemService(AudioManager::class.java)
            tools.playing = audio.isMusicActive
            // Music stops while she listens and talks, and comes back afterwards.
            val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_EXCLUSIVE).setAudioAttributes(
                AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()).build()
            audio.requestAudioFocus(focus)
            later = null
            try {
                act()
            } catch (e: CancellationException) {
                later = null
                status.update { Status(if (brain == null) Doing.STARTING else Doing.IDLE, it.heard, it.reply) }
                throw e
            } catch (e: Exception) {
                journal.add("Problem: $e")
                later = null
                status.update { Status(Doing.PROBLEM, it.heard, trouble = "Something in me broke: ${e.message}. Tap to try again.") }
                speaker.cue(Cue.PROBLEM)
            } finally {
                audio.abandonAudioFocusRequest(focus)
                last = SystemClock.elapsedRealtime()
            }
            later?.invoke()
        }
    }

    private var later: (() -> Unit)? = null

    /** Returns whether she asked something back. */
    private suspend fun answer(words: String): Boolean {
        status.value = Status(Doing.THINKING, heard = words)
        val brain = wake().await()
        val start = SystemClock.elapsedRealtime()
        if (start - last > FORGET_MS) withContext(thinking) { brain.forget() }
        val now = LocalDateTime.now()
        val choice = withContext(thinking) { brain.choose(words, now) }
        journal.add("Chose after ${SystemClock.elapsedRealtime() - start} ms: " +
            if (choice is Brain.Choice.Act) "${choice.tool} ${choice.arguments}" else choice.javaClass.simpleName)
        when (choice) {
            is Brain.Choice.Ask -> say(flowOf(choice.question))
            Brain.Choice.Chat -> say(brain.chat(words, now).flowOn(thinking))
            Brain.Choice.Cannot -> say(told(brain, words, Done("I can't do that on this phone yet.")))
            is Brain.Choice.Act -> {
                val done = tools.run(choice.tool, choice.arguments)
                journal.add("Did: ${done.told}")
                later = done.later
                val written = CompletableDeferred<Unit>()
                coroutineScope {
                    launch {
                        written.await()
                        withContext(thinking) { brain.settle(done.told) }
                    }
                    say(told(brain, words, done).onCompletion { written.complete(Unit) })
                }
                return !done.worked && done.told.endsWith("?")
            }
        }
        return choice is Brain.Choice.Ask
    }

    /** The facts from the app, at once, and then her remark. When something is wrong, only the facts. */
    private fun told(brain: Brain, words: String, done: Done): Flow<String> = flow {
        emit(done.told + " ")
        if (done.worked) emitAll(brain.remark(words, done.told).flowOn(thinking))
    }

    private suspend fun say(text: Flow<String>) {
        var said = ""
        speaker.say(text.onEach { piece ->
            said += piece
            status.update { it.copy(doing = Doing.SPEAKING, reply = said.trim()) }
        }.buffer(Channel.UNLIMITED))   // she writes on, even while her voice is still loading
        journal.add("Said: $said")
    }

    private companion object {
        const val KEEP_MS = 5 * 60_000L
        const val FORGET_MS = 10 * 60_000L
    }
}

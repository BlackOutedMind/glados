package glados.phone

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.PowerManager
import android.os.Process
import android.os.SystemClock
import android.system.Os
import com.google.protobuf.MessageLite
import glados.phone.ears.Ears
import glados.phone.ears.Echo
import glados.phone.ears.WakeWords
import glados.phone.home.Doing
import glados.phone.home.EspHomeServer
import glados.phone.home.Entities
import glados.phone.home.Satellite
import glados.phone.mouth.Music
import glados.phone.mouth.Speaker
import glados.phone.proto.*
import glados.phone.voice.Voice
import glados.phone.voice.VoiceServer
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import java.io.File
import java.util.concurrent.Executors
import kotlin.concurrent.thread
import kotlinx.coroutines.asCoroutineDispatcher

/** Holds everything together and keeps running in the background. */
class HomeService : Service() {
    lateinit var settings: Settings
        private set
    lateinit var journal: Journal
        private set
    lateinit var satellite: Satellite
        private set
    lateinit var speaker: Speaker
        private set
    private lateinit var ears: Ears
    private lateinit var echo: Echo
    private lateinit var surroundings: Surroundings
    private lateinit var home: EspHomeServer
    private lateinit var music: Music
    private lateinit var wake: PowerManager.WakeLock
    private lateinit var wifi: WifiManager.WifiLock
    private val brain = Executors.newSingleThreadExecutor { Thread(it, "satellite") }.asCoroutineDispatcher()
    private val scope = CoroutineScope(SupervisorJob() + brain)
    private val main = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    @Volatile private var voice: Voice? = null
    @Volatile private var voiceServer: VoiceServer? = null
    @Volatile private var playing = MediaPlayerState.MEDIA_PLAYER_STATE_IDLE
    private val troubles = MutableStateFlow(mapOf<String, String>())

    /** How loud it is around the phone, for the screen. */
    @Volatile var around = 0f
        private set

    override fun onBind(intent: Intent?) = null

    override fun onCreate() {
        super.onCreate()
        settings = Settings(this)
        journal = Journal(File(filesDir, "journal.txt"))
        getSystemService(NotificationManager::class.java)
            .createNotificationChannel(NotificationChannel(CHANNEL, "While she is awake", NotificationManager.IMPORTANCE_LOW))
        try {
            val types = ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK or
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else 0
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) startForeground(1, notification("Waking up"), types)
            else startForeground(1, notification("Waking up"))
        } catch (e: RuntimeException) {
            // Android only allows the microphone to an app that was on the screen. The guard opens it.
            journal.add("Couldn't start in the background: ${e.message}")
            stopSelf()
            return
        }
        start()
        running.value = this
    }

    private fun start() {
        journal.add("Version ${packageManager.getPackageInfo(packageName, 0).versionName} starts on ${Build.MODEL}, Android ${Build.VERSION.RELEASE}")
        wake = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "glados:awake").apply { acquire() }
        @Suppress("DEPRECATION")
        wifi = getSystemService(WifiManager::class.java).createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "glados:home").apply { acquire() }

        val words = { WakeWords(listOf(WakeWords.load(assets, "hey_glados.json"), WakeWords.load(assets, "wake/stop.json"))) }
        echo = Echo(words).also { thread(name = "echo loader") { it.prepare() } }
        speaker = Speaker(this, { voice }, echo, journal::add).apply { volume = settings.volume; muted = settings.silent }
        music = Music(this) { playing = it; home.sendStates() }
        satellite = Satellite(scope, speaker, { home.send(it) }, journal::add, SystemClock::elapsedRealtime)
        home = EspHomeServer(PORT, Things(), { yes -> scope.launch { satellite.connected(yes) } }, ::receive, { trouble("port", it) }, journal::add)
        home.start()
        register()
        surroundings = Surroundings(this, ::trouble, journal::add)

        ears = Ears(
            load = words,
            cutoff = { settings.cutoff },
            onSound = { sound -> scope.launch { satellite.hear(sound) } },
            onLevel = { around = it },
            onWord = { word ->
                if (echo.covers(word)) journal.add("Heard herself say something like \"$word\"")
                else scope.launch { if (word == "Stop") satellite.stopWord() else satellite.wake(word) }
            },
            onProblem = { trouble("ears", it) },
            log = journal::add,
        ).apply { muted = settings.deaf }
        ears.start()
        satellite.change { copy(muted = settings.deaf, doing = Doing.OFFLINE) }
        if (settings.ownVoice) thread(name = "voice loader") { loadVoice() } else journal.add("Her own voice is turned off")

        main.launch { satellite.status.map { it.doing }.distinctUntilChanged().collect(::onDoing) }
    }

    private fun loadVoice() {
        try {
            val folder = VoiceFiles.ready(this) {
                journal.add("Unpacking her voice")
                trouble("voice", "Unpacking my voice")
            }
            trouble("voice", "Loading my voice")
            val cores = fastCores()
            // The models' threads start from this one, and take over its cores and priority.
            Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
            if (cores.isNotEmpty() && !Native.useCores(cores.toIntArray())) journal.add("Android chose the cores itself")
            val start = SystemClock.elapsedRealtime()
            Os.setenv("ORT_DISABLE_TELEMETRY", "1", true)   // only counts before the library starts
            val made = Voice(folder, cores.size.takeIf { it > 0 } ?: 4, journal::add)
            kotlinx.coroutines.runBlocking { made.say("Hello.").collect {} }   // the first one is slow
            voice = made
            journal.add("Her voice is ready on ${cores.size} cores after ${(SystemClock.elapsedRealtime() - start) / 1000} s")
            voiceServer = VoiceServer(VOICE_PORT, made.styles, { text, style -> made.say(text, style) }, journal::add).also { it.start() }
            trouble("voice", null)
            satellite.change { copy(voice = true) }
        } catch (e: Exception) {
            journal.add("Her voice didn't load: $e")
            trouble("voice", "My own voice didn't load")
        }
    }

    /** All but the slowest kind, which would only hold the others up. */
    private fun fastCores(): List<Int> = runCatching {
        val speeds = (0 until Runtime.getRuntime().availableProcessors()).associateWith {
            File("/sys/devices/system/cpu/cpu$it/cpufreq/cpuinfo_max_freq").readText().trim().toInt()
        }
        speeds.filterValues { it > speeds.values.min() }.keys.toList()
    }.getOrDefault(emptyList())

    private fun trouble(what: String, text: String?) {
        synchronized(troubles) { troubles.value = if (text == null) troubles.value - what else troubles.value + (what to text) }
        satellite.change { copy(trouble = troubles.value.values.firstOrNull().orEmpty()) }
    }

    private var focus: AudioFocusRequest? = null

    private fun onDoing(doing: Doing) {
        val busy = doing != Doing.IDLE && doing != Doing.OFFLINE && doing != Doing.STARTING
        val audio = getSystemService(AudioManager::class.java)
        if (busy && focus == null) {
            focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK).setAudioAttributes(
                AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build(),
            ).build().also(audio::requestAudioFocus)
        } else if (!busy) {
            focus?.let(audio::abandonAudioFocusRequest)
            focus = null
        }
        if (!busy) getSystemService(NotificationManager::class.java)
            .notify(1, notification(if (doing == Doing.IDLE) "Listening for \"Hey GLaDOS\"" else "Waiting for Home Assistant"))
    }

    private fun notification(text: String): Notification = Notification.Builder(this, CHANNEL)
        .setSmallIcon(R.drawable.eye_small).setContentTitle(text).setOngoing(true).setShowWhen(false)
        .setContentIntent(PendingIntent.getActivity(this, 0, Intent(this, FaceActivity::class.java), PendingIntent.FLAG_IMMUTABLE)).build()

    // Taps on the screen

    fun tap() {
        scope.launch {
            when (satellite.status.value.doing) {
                Doing.SPEAKING, Doing.RINGING, Doing.THINKING -> satellite.hush()
                else -> satellite.wake()
            }
        }
    }

    fun deafen(yes: Boolean) {
        settings.deaf = yes
        ears.muted = yes
        around = 0f
        satellite.change { copy(muted = yes) }
        home.sendStates()
        journal.add(if (yes) "Microphone off" else "Microphone on")
    }

    /** From the settings, to try the voice. */
    fun test(): Job = scope.launch {
        if (!speaker.say("This is a test of the voice. If you can hear it, one of us is working.")) journal.add("No voice to test")
    }

    // Home Assistant

    private inner class Things : Entities {
        private val macAddress = settings.identity
        override val device: DeviceInfoResponse = DeviceInfoResponse.newBuilder().setName(settings.name).setFriendlyName(settings.name)
            .setMacAddress(macAddress).setManufacturer(Build.MANUFACTURER).setModel(Build.MODEL).setEsphomeVersion(ESPHOME)
            .setVoiceAssistantFeatureFlags(FEATURES).build()

        // The names and numbers are Ava's, so that a phone that ran Ava stays the same device.
        override fun list(): List<MessageLite> = listOf(
            ListEntitiesMediaPlayerResponse.newBuilder().setKey(PLAYER).setObjectId("media_player").setName("Media Player").setSupportsPause(true).build(),
            ListEntitiesSwitchResponse.newBuilder().setKey(MUTE).setObjectId("mute_microphone").setName("Mute Microphone")
                .setIcon("mdi:microphone-off").setEntityCategory(1).build(),
        )

        override fun states(): List<MessageLite> = listOf(
            MediaPlayerStateResponse.newBuilder().setKey(PLAYER).setState(playing).setVolume(settings.volume).setMuted(settings.silent).build(),
            SwitchStateResponse.newBuilder().setKey(MUTE).setState(settings.deaf).build(),
        )
    }

    private fun receive(message: MessageLite) {
        when (message) {
            is SwitchCommandRequest -> if (message.key == MUTE) deafen(message.state)
            is MediaPlayerCommandRequest -> if (message.key == PLAYER) main.launch { command(message) }
            is VoiceAssistantConfigurationRequest -> home.send(VoiceAssistantConfigurationResponse.newBuilder()
                .addAvailableWakeWords(VoiceAssistantWakeWord.newBuilder().setId("hey_glados").setWakeWord("Hey GLaDOS").addTrainedLanguages("en"))
                .addActiveWakeWords("hey_glados").setMaxActiveWakeWords(1).build())
            else -> scope.launch { satellite.message(message) }
        }
    }

    private fun command(request: MediaPlayerCommandRequest) {
        if (request.hasVolume) settings.volume = request.volume.coerceIn(0f, 1f)
        if (request.hasCommand) when (request.command) {
            MediaPlayerCommand.MEDIA_PLAYER_COMMAND_PLAY -> music.pause(false)
            MediaPlayerCommand.MEDIA_PLAYER_COMMAND_PAUSE -> music.pause(true)
            MediaPlayerCommand.MEDIA_PLAYER_COMMAND_STOP -> music.stop()
            MediaPlayerCommand.MEDIA_PLAYER_COMMAND_MUTE -> settings.silent = true
            MediaPlayerCommand.MEDIA_PLAYER_COMMAND_UNMUTE -> settings.silent = false
            else -> {}
        }
        speaker.volume = settings.volume
        speaker.muted = settings.silent
        val volume = if (settings.silent) 0f else settings.volume
        if (request.hasMediaUrl) music.play(request.mediaUrl, volume) else music.volume(volume)
        home.sendStates()
    }

    private val registration = object : NsdManager.RegistrationListener {
        override fun onServiceRegistered(info: NsdServiceInfo) {}
        override fun onServiceUnregistered(info: NsdServiceInfo) {}
        override fun onRegistrationFailed(info: NsdServiceInfo, error: Int) = journal.add("Home Assistant won't find the phone by itself (error $error)")
        override fun onUnregistrationFailed(info: NsdServiceInfo, error: Int) {}
    }

    /** So that Home Assistant discovers the phone. */
    private fun register() {
        val info = NsdServiceInfo().apply {
            serviceName = settings.name
            serviceType = "_esphomelib._tcp"
            port = PORT
            mapOf("version" to ESPHOME, "mac" to settings.identity.replace(":", "").lowercase(), "friendly_name" to settings.name,
                "board" to "phone", "platform" to "HOST", "network" to "wifi").forEach { (key, value) -> setAttribute(key, value) }
        }
        getSystemService(NsdManager::class.java).registerService(info, NsdManager.PROTOCOL_DNS_SD, registration)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // Android brought her back after closing her. Without the screen it may give her a silent microphone.
        if (intent == null) Guard.open(this, "Android")
        return START_STICKY
    }

    override fun onDestroy() {
        if (running.value === this) {
            running.value = null
            journal.add("Stopped")
            ears.close()
            echo.close()
            surroundings.close()
            home.close()
            voiceServer?.close()
            music.close()
            runCatching { getSystemService(NsdManager::class.java).unregisterService(registration) }
            wifi.release()
            wake.release()
            scope.cancel()
            main.cancel()
            thread { voice?.close() }
        }
        brain.close()
        super.onDestroy()
    }

    companion object {
        /** The one that is running, if any. */
        val running = MutableStateFlow<HomeService?>(null)

        private const val CHANNEL = "awake"
        private const val PORT = 6053
        private const val VOICE_PORT = 10201
        private const val ESPHOME = "2025.9.0"
        private const val PLAYER = 0
        private const val MUTE = 1
        private const val FEATURES = 1 or 4 or 8 or 16 or 32   // assistant, sound over this connection, timers, announcements, questions
    }
}

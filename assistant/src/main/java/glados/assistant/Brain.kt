package glados.assistant

import com.google.ai.edge.litertlm.Backend
import com.google.ai.edge.litertlm.Content
import com.google.ai.edge.litertlm.Contents
import com.google.ai.edge.litertlm.Conversation
import com.google.ai.edge.litertlm.ConversationConfig
import com.google.ai.edge.litertlm.Engine
import com.google.ai.edge.litertlm.EngineConfig
import com.google.ai.edge.litertlm.Message
import com.google.ai.edge.litertlm.OpenApiTool
import com.google.ai.edge.litertlm.SamplerConfig
import com.google.ai.edge.litertlm.ToolCall
import com.google.ai.edge.litertlm.tool
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.map
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * Gemma, on this phone. The small model can't pick a tool, keep to the facts and be GLaDOS all at once: asked for all three,
 * it says in character that it has set an alarm, and sets none. So it gets one job at a time, each with its own instructions:
 * [hear] writes down what was said, [choose] picks what to do, and [remark] and [chat] are her.
 *
 * One thread at a time.
 */
class Brain(model: String, cache: String, graphics: Boolean, private val read: (String) -> String) : AutoCloseable {
    sealed interface Choice {
        /** Something to do on the phone. */
        class Act(val tool: String, val arguments: Map<String, Any?>) : Choice
        /** She needs to know more first. */
        class Ask(val question: String) : Choice
        /** Something nobody has taught her to do. */
        data object Cannot : Choice
        /** Just talk. */
        data object Chat : Choice
    }

    private val engine = Engine(EngineConfig(modelPath = model, backend = if (graphics) Backend.GPU() else Backend.CPU(), audioBackend = Backend.CPU(),
        maxNumTokens = TOKENS, cacheDir = cache)).apply { initialize() }

    // Each of these has read its instructions already, and is copied for every use.
    private val chooser = conversation(read("choose.md"), examples(), EXACT, tools())
    private val mocker = conversation(read("remark.md"), remarks(), LIVELY)
    private var choosing: Conversation? = null
    private var chatting: Conversation? = null
    private var called: String? = null

    /** What is said in a WAV file, or nothing. */
    fun hear(wav: ByteArray): String = engine.createConversation(ConversationConfig(samplerConfig = EXACT)).use { listener ->
        listener.sendMessage(Contents.of(Content.AudioBytes(wav), Content.Text(HEAR))).words().trim()
            .takeUnless { "Transcribe the following" in it }.orEmpty()   // what it says when there are no words
    }

    fun choose(words: String, now: LocalDateTime): Choice {
        if (called != null) forget(choosing = true)   // cut off before it knew what came of it
        val chooser = choosing ?: this.chooser.clone().also { choosing = it }
        val answer = chooser.sendMessage("[${now.format(NOW)}] $words")
        answer.toolCalls.firstOrNull()?.let {
            called = it.name
            return Choice.Act(it.name, it.arguments)
        }
        val said = answer.words().trim()
        return when {
            said.uppercase().startsWith("CANNOT") -> Choice.Cannot
            said.endsWith("?") -> Choice.Ask(said)
            else -> Choice.Chat
        }
    }

    /** Tells the part that chooses what came of it, so that it understands what is said next. Best while she is talking, as it takes a moment. */
    fun settle(told: String) {
        val tool = called ?: return
        called = null
        choosing?.sendMessage(Message.tool(Contents.of(Content.ToolResponse(tool, told))))
        if ((choosing?.getTokenCount() ?: 0) > TOKENS - ROOM) forget(choosing = true)
    }

    /** Her comment on something that was done. She has no part in the facts, which the app says itself. */
    fun remark(words: String, told: String): Flow<String> = flow {
        mocker.clone().use { mocker -> mocker.sendMessageStream(wanted(words, told)).map { it.words() }.collect { emit(it) } }
    }

    fun chat(words: String, now: LocalDateTime): Flow<String> = flow {
        if ((chatting?.getTokenCount() ?: 0) > TOKENS - ROOM) forget(chatting = true)
        val chatter = chatting ?: conversation("${read("persona.md")}Today is ${now.format(TODAY)}.\n", emptyList(), LIVELY).also { chatting = it }
        var complete = false
        try {
            chatter.sendMessageStream(words).map { it.words() }.collect { emit(it) }
            complete = true
        } finally {
            if (!complete) forget(chatting = true)   // half an answer would confuse her
        }
    }

    /** Starts afresh, as after a while nobody means the last thing they said any more. */
    fun forget() = forget(choosing = true, chatting = true)

    private fun forget(choosing: Boolean = false, chatting: Boolean = false) {
        if (choosing) { this.choosing?.close(); this.choosing = null; called = null }
        if (chatting) { this.chatting?.close(); this.chatting = null }
    }

    /** Whether it works on this phone, which with a graphics chip isn't certain. */
    fun works(): Boolean {
        val choice = choose("Turn it up", LocalDateTime.of(2026, 6, 9, 14, 20))
        hear(Wav.of(ShortArray(Wav.RATE)))
        forget()
        return (choice as? Choice.Act)?.tool == "control_music"
    }

    override fun close() {
        forget()
        chooser.close()
        mocker.close()
        engine.close()
    }

    private fun conversation(instructions: String, earlier: List<Message>, sampler: SamplerConfig, tools: List<OpenApiTool> = emptyList()) =
        engine.createConversation(ConversationConfig(systemInstruction = Contents.of(instructions), initialMessages = earlier,
            tools = tools.map { tool(it) }, samplerConfig = sampler, automaticToolCalling = false, prefillPrefaceOnInit = true))

    private fun tools(): List<OpenApiTool> = JSONArray(read("tools.json")).objects().map { spec ->
        object : OpenApiTool {
            override fun getToolDescriptionJsonString() = spec.toString()
            override fun execute(paramsJsonString: String) = error("the app does that itself")
        }
    }

    private fun examples(): List<Message> = JSONArray(read("examples.json")).objects().flatMap { example ->
        val asked = Message.user("[$EXAMPLE_DAY] ${example.getString("say")}")
        if (example.has("answer")) return@flatMap listOf(asked, Message.model(example.getString("answer")))
        val tool = example.getString("tool")
        val arguments = example.getJSONObject("arguments")
        listOf(asked, Message.model(Contents.of(emptyList<Content>()), listOf(ToolCall(tool, arguments.keys().asSequence().associateWith { arguments.get(it) }))),
            Message.tool(Contents.of(Content.ToolResponse(tool, "done"))), Message.model("DONE"))
    }

    private fun remarks(): List<Message> = JSONArray(read("remarks.json")).objects().flatMap {
        listOf(Message.user(wanted(it.getString("say"), it.getString("told"))), Message.model(it.getString("remark")))
    }

    private fun wanted(words: String, told: String) = "They wanted: $words\nThey were told: $told"
    private fun JSONArray.objects(): List<JSONObject> = List(length()) { getJSONObject(it) }
    private fun Message.words() = contents.contents.filterIsInstance<Content.Text>().joinToString("") { it.text }

    companion object {
        private const val TOKENS = 4096
        private const val ROOM = 700   // for one more question and its answer
        private const val HEAR = "Transcribe the following speech segment in English into English text. " +
            "Only output the transcription, with no newlines. When transcribing numbers, write the digits."
        private const val EXAMPLE_DAY = "Tuesday 9 June 2026, 14:20"
        private val NOW = DateTimeFormatter.ofPattern("EEEE d MMMM yyyy, HH:mm", Locale.US)
        private val TODAY = DateTimeFormatter.ofPattern("EEEE d MMMM yyyy", Locale.US)
        private val EXACT = SamplerConfig(topK = 1, topP = 1.0, temperature = 1.0)
        private val LIVELY = SamplerConfig(topK = 64, topP = 0.95, temperature = 0.7)
    }
}

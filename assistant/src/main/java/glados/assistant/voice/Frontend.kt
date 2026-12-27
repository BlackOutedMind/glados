package glados.assistant.voice

import java.io.DataInputStream
import java.io.InputStream
import java.util.regex.Pattern
import kotlin.math.exp
import kotlin.math.tanh

/** What her voice model reads: the text's pieces, its sounds and their tones, and which piece each sound belongs to. */
class Reading(val pieces: LongArray, val sounds: LongArray, val tones: LongArray, val pieceOfSound: IntArray)

/**
 * From a sentence to numbers, as style-bert-vits2 does it for English. phone/convert.py makes the files,
 * and phone/app/README.md says how to compare the two.
 */
class Frontend(private val open: (String) -> InputStream) {
    private val pieces = HashMap<String, Int>(180_000)
    private val scores: FloatArray
    private val longest: Int
    private val known = HashMap<String, List<String>>(180_000)
    private val other = HashMap<String, List<String>>(20_000)
    private val sounds = open("sounds.txt").bufferedReader().readLines()
    private val symbols = open("symbols.txt").bufferedReader().readLines().withIndex().associate { it.value to it.index }
    private val weights = Weights(open("numbers.bin"))
    val styles: Map<String, FloatArray> = weights.all.filterKeys { it.startsWith("style ") }.mapKeys { it.key.drop(6) }.mapValues { it.value.values }

    init {
        val found = ArrayList<Float>(130_000)
        open("pieces.txt").bufferedReader().forEachLine { line ->
            val cut = line.lastIndexOf('\t')
            pieces[line.substring(0, cut)] = found.size
            found += line.substring(cut + 1).toFloat()
        }
        scores = found.toFloatArray()
        longest = pieces.keys.maxOf { it.length }
        words("known.txt", known)
        words("other.txt", other)
    }

    private fun words(name: String, into: HashMap<String, List<String>>) = open(name).bufferedReader().forEachLine { line ->
        val (word, sounds) = line.split('\t')
        into[word] = sounds.split(' ')
    }

    fun read(sentence: String): Reading {
        val text = normalize(sentence)
        val tokens = tokenize(text)
        val phones = mutableListOf("_")
        val tones = mutableListOf(0)
        val perToken = mutableListOf(1)
        for (word in words(tokens)) {
            val before = phones.size
            // With an apostrophe the pieces are looked up as one word.
            for (part in if (word.size > 1 && "'" in word) listOf(word.joinToString("")) else word) {
                if (part in MARKS) {
                    phones += part
                    tones += 0
                    continue
                }
                for (sound in known[part.lowercase()] ?: pronounce(part)) {
                    val isSound = sound[0] in 'A'..'Z'
                    val stressed = sound.last().isDigit()
                    val name = if (isSound) sound.trimEnd('0', '1', '2').lowercase() else sound
                    phones += (if (name == "v") "V" else name).takeIf { it in symbols } ?: "UNK"
                    tones += if (!isSound) 0 else if (stressed) sound.last() - '0' + 1 else 3
                }
            }
            // Shared out evenly over the word's pieces
            val made = phones.size - before
            for (i in word.indices) perToken += made / word.size + if (i < made % word.size) 1 else 0
        }
        phones += "_"
        tones += 0
        perToken += 1

        val ids = longArrayOf(pieces.getValue("[CLS]").toLong(), *tokens.map { pieces.getValue(it).toLong() }.toLongArray(),
            pieces.getValue("[SEP]").toLong())
        // The model wants a blank before, between and after the sounds.
        val n = 2 * phones.size + 1
        val soundIds = LongArray(n) { if (it % 2 == 1) symbols.getValue(phones[it / 2]).toLong() else 0 }
        val toneIds = LongArray(n) { if (it % 2 == 1) (tones[it / 2] + FIRST_ENGLISH_TONE).toLong() else 0 }
        val pieceOfSound = IntArray(n)
        var at = 0
        for ((piece, count) in perToken.withIndex()) repeat(2 * count + if (piece == 0) 1 else 0) { pieceOfSound[at++] = piece }
        check(at == n) { sentence }
        return Reading(ids, soundIds, toneIds, pieceOfSound)
    }

    internal fun normalize(sentence: String): String {
        val text = Numbers.spellOut(sentence).map { REPLACE[it] ?: it }.joinToString("")
        return MARK_BEFORE_WORD.matcher(text).replaceAll("$1 $2")
    }

    /** DeBERTa v3's tokenizer (SentencePiece unigram) for the plain ASCII that [SpeechText.clean] leaves. */
    internal fun tokenize(original: String): List<String> {
        var text = original.trimEnd().replace(SPACES, " ").replace(' ', '▁')
        if (text.isEmpty()) return emptyList()
        if (text[0] != '▁') text = "▁$text"
        return WORDS.findAll(text).flatMap { split(it.value) }.toList()
    }

    /** The most likely way to cut a word into known pieces. */
    private fun split(word: String): List<String> {
        val best = DoubleArray(word.length + 1) { if (it == 0) 0.0 else Double.NEGATIVE_INFINITY }
        val from = IntArray(word.length + 1)
        for (end in 1..word.length) for (start in maxOf(0, end - longest) until end) {
            val score = best[start] + scores[pieces[word.substring(start, end)] ?: continue]
            if (score > best[end]) {
                best[end] = score
                from[end] = start
            }
        }
        val out = ArrayDeque<String>()
        var end = word.length
        while (end > 0) {
            out.addFirst(word.substring(from[end], end))
            end = from[end]
        }
        return out
    }

    private fun words(tokens: List<String>): List<List<String>> {
        val words = mutableListOf<MutableList<String>>()
        for ((i, token) in tokens.withIndex()) {
            val next = tokens.getOrNull(i + 1)
            when {
                token.startsWith("▁") -> words += mutableListOf(token.drop(1))
                token in MARKS && (next == null || next.startsWith("▁") || next in MARKS) -> words += mutableListOf(token)
                words.isEmpty() -> words += mutableListOf(token)
                else -> words.last() += token
            }
        }
        return words
    }

    /** g2p_en for one word that isn't in the first list: a second list, else a small neural network guesses. */
    private fun pronounce(text: String): List<String> {
        val plain = text.lowercase().filter { it == ' ' || it in 'a'..'z' || it in "'.,?!-" }
        val found = mutableListOf<String>()
        for (match in WORD.findAll(plain)) {
            val word = match.value
            val listed = other[word] ?: known[word]
            found += when {
                listed != null && listed[0] != "-" -> listed
                word.any { it in 'a'..'z' } -> guess(word)
                else -> listOf(word)
            }
        }
        return found
    }

    private fun guess(word: String): List<String> {
        var h = FloatArray(weights["enc_w_hh"].columns)
        for (letter in word.map { LETTERS.indexOf(it).let { i -> if (i < 0) 1 else i + 3 } } + 2) h = step("enc", weights["enc_emb"].row(letter), h)
        val out = mutableListOf<String>()
        var sound = 2
        repeat(20) {
            h = step("dec", weights["dec_emb"].row(sound), h)
            val y = weights["fc_w"].times(h, weights["fc_b"].values)
            sound = y.indices.maxBy { y[it] }
            if (sound == 3) return out
            out += sounds[sound]
        }
        return out
    }

    private fun step(side: String, x: FloatArray, h: FloatArray): FloatArray {
        val a = weights["${side}_w_ih"].times(x, weights["${side}_b_ih"].values)
        val b = weights["${side}_w_hh"].times(h, weights["${side}_b_hh"].values)
        val n = h.size
        fun gate(i: Int) = 1 / (1 + exp(-(a[i] + b[i])))
        return FloatArray(n) {
            val update = gate(n + it)
            (1 - update) * tanh(a[2 * n + it] + gate(it) * b[2 * n + it]) + update * h[it]
        }
    }

    private class Matrix(val shape: IntArray, val values: FloatArray) {
        val columns get() = shape.last()
        fun row(i: Int) = values.copyOfRange(i * columns, (i + 1) * columns)
        fun times(x: FloatArray, plus: FloatArray) = FloatArray(shape[0]) { r ->
            var sum = plus[r]
            for (c in x.indices) sum += values[r * columns + c] * x[c]
            sum
        }
    }

    private class Weights(file: InputStream) {
        val all: Map<String, Matrix> = DataInputStream(file.buffered(1 shl 16)).use { data ->
            (1..data.readInt()).associate {
                val name = data.readUTF()
                val shape = IntArray(data.readInt()) { data.readInt() }
                val bytes = ByteArray(4 * shape.fold(1, Int::times)).also(data::readFully)
                val values = FloatArray(bytes.size / 4).also { java.nio.ByteBuffer.wrap(bytes).asFloatBuffer().get(it) }
                name to Matrix(shape, values)
            }
        }
        operator fun get(name: String) = all.getValue(name)
    }

    private companion object {
        const val FIRST_ENGLISH_TONE = 8
        const val LETTERS = "abcdefghijklmnopqrstuvwxyz"
        val MARKS = setOf("!", "?", "…", ",", ".", "'", "-")
        val REPLACE = mapOf('\n' to '.', '$' to '.', '"' to '\'', '(' to '\'', ')' to '\'', '[' to '\'', ']' to '\'', '~' to '-')
        val MARK_BEFORE_WORD: Pattern = Pattern.compile("([,;.?!])(\\w)")
        val SPACES = Regex(" {2,}")
        val WORDS = Regex("▁[^▁]*")
        val WORD = Regex("[a-z](?:[a-z'\\-]*[a-z])?|\\.\\.\\.|[^\\sa-z]")
    }
}

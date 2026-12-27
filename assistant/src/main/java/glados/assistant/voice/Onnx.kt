package glados.assistant.voice

import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtLoggingLevel

/** The runtime for the voice and the speech finder. There is only one in an app, and its threads have to be set before anything uses it. */
internal object Onnx {
    val env: OrtEnvironment by lazy {
        // One set of threads for all models, as they rarely work at the same time.
        val options = OrtEnvironment.ThreadingOptions().apply {
            setGlobalIntraOpNumThreads(4)
            setGlobalInterOpNumThreads(1)
        }
        OrtEnvironment.getEnvironment(OrtLoggingLevel.ORT_LOGGING_LEVEL_ERROR, "glados", options).apply { setTelemetry(false) }
    }
}

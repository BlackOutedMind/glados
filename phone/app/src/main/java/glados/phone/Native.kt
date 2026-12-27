package glados.phone

/** src/main/cpp/glados.cpp */
object Native {
    init {
        System.loadLibrary("glados")
    }

    external fun newFeatures(): Long
    external fun freeFeatures(handle: Long)
    external fun features(handle: Long, sound: ShortArray, from: Int, out: FloatArray): Boolean
    external fun useCores(cores: IntArray): Boolean
}

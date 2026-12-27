// What the app needs from C: the sound features the wake word models expect, and the choice of processor cores.
// The features are set up as in ESPHome. Adapted from Ava (github.com/brownard/Ava, Apache 2.0).

#include <jni.h>
#include <sched.h>

#include "tensorflow/lite/experimental/microfrontend/lib/frontend.h"
#include "tensorflow/lite/experimental/microfrontend/lib/frontend_util.h"

static const int RATE = 16000;
static const float SCALE = 0.0390625f;

extern "C" {

JNIEXPORT jlong JNICALL Java_glados_phone_Native_newFeatures(JNIEnv *, jobject) {
    FrontendConfig config;
    FrontendFillConfigWithDefaults(&config);
    config.window.size_ms = 30;
    config.window.step_size_ms = 10;
    config.filterbank.num_channels = 40;
    config.filterbank.lower_band_limit = 125.0;
    config.filterbank.upper_band_limit = 7500.0;
    config.noise_reduction.smoothing_bits = 10;
    config.noise_reduction.even_smoothing = 0.025;
    config.noise_reduction.odd_smoothing = 0.06;
    config.noise_reduction.min_signal_remaining = 0.05;
    config.pcan_gain_control.enable_pcan = 1;
    config.pcan_gain_control.strength = 0.95;
    config.pcan_gain_control.offset = 80.0;
    config.pcan_gain_control.gain_bits = 21;
    config.log_scale.enable_log = 1;
    config.log_scale.scale_shift = 6;
    auto *state = new FrontendState();
    if (!FrontendPopulateState(&config, state, RATE)) {
        delete state;
        return 0;
    }
    return reinterpret_cast<jlong>(state);
}

JNIEXPORT void JNICALL Java_glados_phone_Native_freeFeatures(JNIEnv *, jobject, jlong handle) {
    auto *state = reinterpret_cast<FrontendState *>(handle);
    FrontendFreeStateContents(state);
    delete state;
}

// Takes exactly 10 ms of sound. Writes 40 features and returns true, except for the first calls, which only fill the window.
JNIEXPORT jboolean JNICALL
Java_glados_phone_Native_features(JNIEnv *env, jobject, jlong handle, jshortArray sound, jint from, jfloatArray out) {
    int16_t samples[RATE / 100];
    env->GetShortArrayRegion(sound, from, RATE / 100, samples);
    size_t left = RATE / 100, read = 0;
    int16_t *next = samples;
    bool made = false;
    while (left > 0) {
        FrontendOutput result = FrontendProcessSamples(reinterpret_cast<FrontendState *>(handle), next, left, &read);
        if (result.size == 40) {
            float values[40];
            for (int i = 0; i < 40; i++) values[i] = static_cast<float>(result.values[i]) * SCALE;
            env->SetFloatArrayRegion(out, 0, 40, values);
            made = true;
        }
        if (read == 0) break;
        next += read;
        left -= read;
    }
    return made;
}

// Threads started from here on by the calling thread stay on these cores.
JNIEXPORT jboolean JNICALL Java_glados_phone_Native_useCores(JNIEnv *env, jobject, jintArray cores) {
    cpu_set_t set;
    CPU_ZERO(&set);
    jsize n = env->GetArrayLength(cores);
    jint *list = env->GetIntArrayElements(cores, nullptr);
    for (int i = 0; i < n; i++) CPU_SET(list[i], &set);
    env->ReleaseIntArrayElements(cores, list, JNI_ABORT);
    return sched_setaffinity(0, sizeof(set), &set) == 0;
}

}

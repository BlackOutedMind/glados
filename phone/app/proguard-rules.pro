# Called from C by name
-keep class ai.onnxruntime.** { *; }
-keep class org.tensorflow.lite.** { *; }
-keep class glados.phone.Native { *; }
-dontwarn org.tensorflow.lite.**
# protobuf-lite reads its fields by name
-keepclassmembers class * extends com.google.protobuf.GeneratedMessageLite { <fields>; }

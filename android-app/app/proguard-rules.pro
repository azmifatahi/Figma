# Keep ZolTool application classes intact if minification is enabled in the future
-keep class com.zoltool.app.** { *; }

# OkHttp optional platform annotations
-dontwarn okhttp3.**
-dontwarn okio.**

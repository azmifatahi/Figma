package com.zoltool.app

import android.content.Context
import android.util.AttributeSet
import android.view.MotionEvent
import android.widget.FrameLayout

/** Invalidate an asynchronous focus result if the user interacts in the meantime. */
class RemoteOverlayRoot(context: Context, attrs: AttributeSet? = null) : FrameLayout(context, attrs) {
    var onUserTouch: (() -> Unit)? = null
    override fun dispatchTouchEvent(event: MotionEvent): Boolean {
        if (event.actionMasked == MotionEvent.ACTION_DOWN) onUserTouch?.invoke()
        return super.dispatchTouchEvent(event)
    }
}

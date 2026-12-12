package dev.ohmyhermes.omhmobile

import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.view.View
import android.widget.RemoteViews
import org.json.JSONObject

/**
 * Two buttons under a status line: "omh" opens the terminal on the mobile session, "status" opens the app's Home
 * screen (the computer's status, which also saves a fresh snapshot for every widget). Before a computer is linked both
 * open the app, and the line says to link one.
 */
class OmhActionsWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        draw(context, manager, ids)
    }

    companion object {
        fun refresh(context: Context) {
            val manager = AppWidgetManager.getInstance(context)
            val ids = manager.getAppWidgetIds(ComponentName(context, OmhActionsWidget::class.java))
            if (ids.isNotEmpty()) draw(context, manager, ids)
        }

        private fun draw(context: Context, manager: AppWidgetManager, ids: IntArray) {
            val views = views(context, readSnapshot(context))
            for (id in ids) manager.updateAppWidget(id, views)
        }

        private fun views(context: Context, snap: JSONObject?): RemoteViews {
            val v = RemoteViews(context.packageName, R.layout.omh_actions_widget)
            v.setOnClickPendingIntent(R.id.widget_root, appIntent(context))
            if (snap == null) {
                v.setOnClickPendingIntent(R.id.open_terminal, appIntent(context))
                v.setOnClickPendingIntent(R.id.open_status, appIntent(context))
                v.setTextViewText(R.id.summary, context.getString(R.string.omh_widget_empty))
                return v
            }
            v.setOnClickPendingIntent(R.id.open_terminal, launchIntent(context, OmhWidget.OPEN_TERMINAL))
            v.setOnClickPendingIntent(R.id.open_status, launchIntent(context, OmhWidget.OPEN_HOME))
            v.setTextViewText(R.id.summary, summary(context, snap))
            v.setViewVisibility(R.id.summary, View.VISIBLE)
            return v
        }

        /** "omh @ kami · idle · 1 attached": what the buttons will open onto. */
        private fun summary(context: Context, snap: JSONObject): CharSequence {
            val out = SpannableStringBuilder()
            fun add(s: String, color: Int) {
                val at = out.length
                out.append(s)
                out.setSpan(ForegroundColorSpan(context.getColor(color)), at, out.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
            add("omh", R.color.omh_brand)
            computerName(snap)?.let { add(" @ $it", R.color.omh_muted) }
            val status = snap.obj("status")
            val omh = status?.obj("omh")
            val state = when {
                omh?.bool("live") == true -> "live"
                omh?.bool("active") == true -> "active"
                omh?.bool("live") == false || omh?.bool("active") == false -> "idle"
                else -> null
            }
            if (state != null) add(" · $state", if (state == "live") R.color.omh_brand else R.color.omh_body)
            val session = status?.obj("session")
            when (session?.bool("exists")) {
                true -> add(" · session ${session.num("attached_clients")?.let { "${it.toLong()} attached" } ?: "running"}", R.color.omh_body)
                false -> add(" · no session yet", R.color.omh_quiet)
                null -> {}
            }
            return out
        }
    }
}

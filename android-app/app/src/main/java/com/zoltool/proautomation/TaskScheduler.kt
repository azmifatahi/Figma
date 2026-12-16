package com.zoltool.proautomation

import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.work.CoroutineWorker
import androidx.work.Data
import androidx.work.ExistingWorkPolicy
import androidx.work.ForegroundInfo
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.zoltool.app.R
import com.zoltool.app.SmartBackupScheduler
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * Schedules exact alarms via [AlarmManager] (falling back safely when exact alarm
 * permission is absent) and executes tasks reliably via expedited [WorkManager].
 */
object TaskScheduler {
    const val ACTION_RUN_SCHEDULED_TASK = "com.zoltool.proautomation.ACTION_RUN_SCHEDULED_TASK"
    const val EXTRA_TASK_ID = "extra_task_id"
    const val EXTRA_IS_TEST = "extra_is_test"
    private const val CHANNEL_ID = "zoltool_pro_schedule_channel"

    fun canScheduleExactAlarms(context: Context): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return true
        val am = context.getSystemService(AlarmManager::class.java) ?: return false
        return am.canScheduleExactAlarms()
    }

    private fun buildPendingIntent(context: Context, task: ScheduledTask): PendingIntent {
        val intent = Intent(context, ScheduledTaskReceiver::class.java).apply {
            action = ACTION_RUN_SCHEDULED_TASK
            putExtra(EXTRA_TASK_ID, task.id)
        }
        return PendingIntent.getBroadcast(
            context,
            task.requestCode(),
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    fun scheduleTask(context: Context, task: ScheduledTask): ScheduledTask {
        cancelTask(context, task)
        if (!task.enabled || !ProAccessManager.isFeatureEnabled(context, ProAccessManager.Feature.SCHEDULED_TASKS)) {
            val disabled = task.copy(nextTriggerAtMs = 0L)
            ProAutomationStorage.upsertScheduledTask(context, disabled)
            return disabled
        }
        val nextMs = ScheduleCalculator.computeNextTriggerTimeMs(task, System.currentTimeMillis())
        if (nextMs <= 0L) {
            val done = task.copy(enabled = false, nextTriggerAtMs = 0L)
            ProAutomationStorage.upsertScheduledTask(context, done)
            return done
        }
        val am = context.getSystemService(AlarmManager::class.java)
        if (am != null) {
            val pi = buildPendingIntent(context, task)
            try {
                if (canScheduleExactAlarms(context)) {
                    am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, nextMs, pi)
                } else {
                    am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, nextMs, pi)
                }
            } catch (_: SecurityException) {
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, nextMs, pi)
            }
        }
        val scheduled = task.copy(
            enabled = true,
            status = ScheduledTaskStatus.UPCOMING,
            nextTriggerAtMs = nextMs,
            lastError = "",
        )
        ProAutomationStorage.upsertScheduledTask(context, scheduled)
        return scheduled
    }

    fun cancelTask(context: Context, task: ScheduledTask) {
        val am = context.getSystemService(AlarmManager::class.java) ?: return
        try {
            am.cancel(buildPendingIntent(context, task))
        } catch (_: Exception) {
        }
    }

    fun rescheduleAll(context: Context) {
        val tasks = ProAutomationStorage.loadScheduledTasks(context)
        for (task in tasks) {
            if (task.enabled) {
                scheduleTask(context, task)
            } else {
                cancelTask(context, task)
            }
        }
    }

    fun enqueueImmediateExecution(context: Context, taskId: String, isTest: Boolean = false) {
        val input = Data.Builder()
            .putString(EXTRA_TASK_ID, taskId)
            .putBoolean(EXTRA_IS_TEST, isTest)
            .build()
        val req = OneTimeWorkRequestBuilder<ScheduledTaskWorker>()
            .setInputData(input)
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
            .build()
        val uniqueName = if (isTest) "zoltool_task_test_$taskId" else "zoltool_task_run_$taskId"
        WorkManager.getInstance(context.applicationContext)
            .enqueueUniqueWork(uniqueName, ExistingWorkPolicy.REPLACE, req)
    }

    internal fun ensureChannel(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        val ch = NotificationChannel(
            CHANNEL_ID,
            context.getString(R.string.pro_tab_schedule),
            NotificationManager.IMPORTANCE_DEFAULT,
        )
        nm.createNotificationChannel(ch)
    }

    internal fun postResultNotification(context: Context, title: String, body: String, notifId: Int) {
        ensureChannel(context)
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        val notif = NotificationCompat.Builder(context, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_zoltool_notification)
            .setContentTitle(title)
            .setContentText(body)
            .setAutoCancel(true)
            .build()
        try {
            nm.notify(notifId, notif)
        } catch (_: SecurityException) {
            // POST_NOTIFICATIONS not granted.
        }
    }

    internal fun channelId(): String = CHANNEL_ID
}

class ScheduledTaskReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        if (intent?.action != TaskScheduler.ACTION_RUN_SCHEDULED_TASK) return
        val taskId = intent.getStringExtra(TaskScheduler.EXTRA_TASK_ID) ?: return
        if (!ProAccessManager.isFeatureEnabled(context, ProAccessManager.Feature.SCHEDULED_TASKS)) return
        TaskScheduler.enqueueImmediateExecution(context, taskId, isTest = false)
    }
}

class BootCompletedReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        val action = intent?.action ?: return
        if (action == Intent.ACTION_BOOT_COMPLETED ||
            action == Intent.ACTION_MY_PACKAGE_REPLACED ||
            action == Intent.ACTION_TIME_CHANGED ||
            action == Intent.ACTION_TIMEZONE_CHANGED ||
            action == AlarmManager.ACTION_SCHEDULE_EXACT_ALARM_PERMISSION_STATE_CHANGED
        ) {
            TaskScheduler.rescheduleAll(context)
            SmartBackupScheduler.ensureScheduled(context)
        }
    }
}

class ScheduledTaskWorker(
    appContext: Context,
    params: WorkerParameters,
) : CoroutineWorker(appContext, params) {

    override suspend fun getForegroundInfo(): ForegroundInfo {
        TaskScheduler.ensureChannel(applicationContext)
        val notif = NotificationCompat.Builder(applicationContext, TaskScheduler.channelId())
            .setSmallIcon(R.drawable.ic_zoltool_notification)
            .setContentTitle(applicationContext.getString(R.string.pro_title))
            .setContentText(applicationContext.getString(R.string.pro_task_running))
            .setOngoing(true)
            .build()
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            ForegroundInfo(4105, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_SHORT_SERVICE)
        } else {
            ForegroundInfo(4105, notif)
        }
    }

    override suspend fun doWork(): Result {
        val taskId = inputData.getString(TaskScheduler.EXTRA_TASK_ID) ?: return Result.failure()
        val isTest = inputData.getBoolean(TaskScheduler.EXTRA_IS_TEST, false)
        val task = ProAutomationStorage.getScheduledTaskById(applicationContext, taskId) ?: return Result.success()

        if (!ProAccessManager.isFeatureEnabled(applicationContext, ProAccessManager.Feature.SCHEDULED_TASKS)) {
            return Result.success()
        }

        val prevNextTrigger = task.nextTriggerAtMs
        val prevEnabled = task.enabled
        ProAutomationStorage.upsertScheduledTask(
            applicationContext,
            task.copy(status = ScheduledTaskStatus.RUNNING, lastError = ""),
        )

        val (ok, error) = withContext(Dispatchers.Main) {
            executeTaskAction(task)
        }

        val now = System.currentTimeMillis()
        val finalTask = if (isTest) {
            task.copy(
                enabled = prevEnabled,
                nextTriggerAtMs = prevNextTrigger,
                status = if (ok) {
                    if (prevEnabled && prevNextTrigger > now) ScheduledTaskStatus.UPCOMING else ScheduledTaskStatus.COMPLETED
                } else {
                    ScheduledTaskStatus.FAILED
                },
                lastRunAtMs = now,
                lastError = error ?: "",
            )
        } else if (ok) {
            if (task.repeat == ScheduleRepeat.ONCE) {
                task.copy(
                    enabled = false,
                    status = ScheduledTaskStatus.COMPLETED,
                    lastRunAtMs = now,
                    lastError = "",
                    nextTriggerAtMs = 0L,
                )
            } else {
                val updated = task.copy(
                    enabled = true,
                    status = ScheduledTaskStatus.UPCOMING,
                    lastRunAtMs = now,
                    lastError = "",
                )
                TaskScheduler.scheduleTask(applicationContext, updated)
            }
        } else {
            if (task.repeat == ScheduleRepeat.ONCE) {
                task.copy(
                    enabled = false,
                    status = ScheduledTaskStatus.FAILED,
                    lastRunAtMs = now,
                    lastError = error ?: applicationContext.getString(R.string.pro_status_failed),
                    nextTriggerAtMs = 0L,
                )
            } else {
                val rescheduled = TaskScheduler.scheduleTask(applicationContext, task.copy(enabled = true))
                rescheduled.copy(
                    status = ScheduledTaskStatus.FAILED,
                    lastRunAtMs = now,
                    lastError = error ?: applicationContext.getString(R.string.pro_status_failed),
                )
            }
        }

        ProAutomationStorage.upsertScheduledTask(applicationContext, finalTask)
        val statusMsg = if (ok) {
            applicationContext.getString(R.string.pro_task_notif_ok, task.name)
        } else {
            applicationContext.getString(R.string.pro_task_notif_fail, task.name, error ?: "")
        }
        TaskScheduler.postResultNotification(
            applicationContext,
            applicationContext.getString(R.string.pro_title),
            statusMsg,
            4200 + (task.requestCode() % 500),
        )
        return Result.success()
    }

    private suspend fun executeTaskAction(task: ScheduledTask): Pair<Boolean, String?> {
        return when (task.actionType) {
            ScheduledActionType.OPEN_APP -> {
                val ok = ProAccessibilityService.openApp(applicationContext, task.targetPackage)
                ok to if (ok) null else applicationContext.getString(R.string.pro_err_open_app)
            }

            ScheduledActionType.RUN_LOCAL_MACRO -> {
                val macro = ProAutomationStorage.getGestureMacroById(applicationContext, task.localMacroId)
                    ?: return false to applicationContext.getString(R.string.pro_err_macro_missing)
                if (!ProAccessibilityService.isConnected()) {
                    return false to applicationContext.getString(R.string.pro_a11y_required_short)
                }
                val done = CompletableDeferred<Pair<Boolean, String?>>()
                ProAccessibilityService.playMacro(applicationContext, macro) { ok, err ->
                    done.complete(ok to err)
                }
                done.await()
            }

            ScheduledActionType.WHATSAPP_SEND -> {
                val svc = ProAccessibilityService.instance
                    ?: return false to applicationContext.getString(R.string.pro_a11y_required_short)
                // Always send exact fixed user text verbatim (never inject current time).
                val exactText = ScheduleCalculator.resolveMessageText(task)
                svc.sendWhatsAppMessageSuspend(
                    phone = task.contactPhone,
                    contactName = task.contactName,
                    exactMessageText = exactText,
                )
            }
        }
    }
}

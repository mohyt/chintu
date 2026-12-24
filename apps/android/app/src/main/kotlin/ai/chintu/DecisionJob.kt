package ai.chintu

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import java.util.concurrent.Executors

/**
 * Looks for new board decisions on every paired computer while the app is closed and no task is being watched,
 * so a decision reaches the phone without opening Chintu (FR-36). Android runs periodic jobs at most every
 * 15 minutes and only with a network; TaskWatchService and the open app poll more often.
 */
class DecisionJob : JobService() {
    companion object {
        private const val JOB_ID = 4401
        private const val EVERY_MS = 15 * 60 * 1000L

        /** Schedule once; repeated calls keep the existing job. */
        fun schedule(context: Context) {
            val scheduler = context.getSystemService(JobScheduler::class.java) ?: return
            if (scheduler.getPendingJob(JOB_ID) != null) return
            scheduler.schedule(JobInfo.Builder(JOB_ID, ComponentName(context, DecisionJob::class.java))
                .setPeriodic(EVERY_MS)
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPersisted(true)
                .build())
        }
    }

    private val executor = Executors.newSingleThreadExecutor()

    override fun onStartJob(params: JobParameters): Boolean {
        executor.execute {
            Decisions.channel(this)
            for (computer in ComputerStore(this).all()) {
                try {
                    val store = ClientStore(this, computer.url)
                    if (!store.isPaired()) continue
                    val api = GatewayApi(computer.url, store.token() ?: continue)
                    if (!Decisions.boardOn(api.call("GET", "/api/v1/info"))) continue
                    Decisions.notify(this, computer.url, computer.name, Decisions.poll(this, computer.url, api).fresh)
                    Decisions.announce(this, computer.url, computer.name, api)
                } catch (_: Exception) { /* offline or an older gateway: try again next time */ }
            }
            jobFinished(params, false)
        }
        return true
    }

    override fun onStopJob(params: JobParameters): Boolean = true

    override fun onDestroy() { executor.shutdownNow(); super.onDestroy() }
}

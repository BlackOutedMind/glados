package glados.phone

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.ConnectivityManager
import android.net.Network
import android.os.BatteryManager

/** Notes when the network or the charger goes away, as from outside that looks the same as a crash. */
class Surroundings(
    private val context: Context,
    private val trouble: (what: String, text: String?) -> Unit,
    private val log: (String) -> Unit,
) : AutoCloseable {
    private val networks = context.getSystemService(ConnectivityManager::class.java)
    private var charging: Boolean? = null
    private var level = -1

    private val network = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            log("Network is there")
            trouble("network", null)
        }
        override fun onLost(network: Network) = gone()
    }

    private val battery = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            val now = 100 * intent.getIntExtra(BatteryManager.EXTRA_LEVEL, 0) / intent.getIntExtra(BatteryManager.EXTRA_SCALE, 100).coerceAtLeast(1)
            val plugged = intent.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0
            if (plugged == charging && now / 10 == level / 10) return
            charging = plugged
            level = now
            log("Battery at $now%, ${if (plugged) "plugged in" else "not plugged in"}")
            trouble("battery", if (!plugged && now < LOW) "Battery at $now%, not plugged in" else null)
        }
    }

    private fun gone() {
        log("Network is gone")
        trouble("network", "No network")
    }

    init {
        if (networks.activeNetwork == null) gone()
        networks.registerDefaultNetworkCallback(network)
        context.registerReceiver(battery, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
    }

    override fun close() {
        networks.unregisterNetworkCallback(network)
        context.unregisterReceiver(battery)
    }

    private companion object {
        const val LOW = 30
    }
}

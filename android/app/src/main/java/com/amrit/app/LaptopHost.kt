package com.amrit.app

/**
 * The only hosts this app will open a connection to: literal IPv4 addresses inside the
 * Tailscale range 100.64.0.0/10. No names (so no DNS), no IPv6, no leading zeros.
 */
object LaptopHost {
    private val IPV4 = Regex("""(0|[1-9][0-9]{0,2})(\.(0|[1-9][0-9]{0,2})){3}""")

    fun isAllowed(host: String): Boolean {
        if (!IPV4.matches(host)) return false
        val parts = host.split(".").map { it.toInt() }
        return parts.all { it <= 255 } && parts[0] == 100 && parts[1] in 64..127
    }

    fun isAllowedPort(port: Int): Boolean = port in 1..65535
}

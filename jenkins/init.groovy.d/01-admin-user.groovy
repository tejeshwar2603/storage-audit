// Runs at every Jenkins start. On first start it creates the admin user from
// JENKINS_ADMIN_USER / JENKINS_ADMIN_PASSWORD (.env), so no browser setup wizard is needed.
import jenkins.model.Jenkins
import hudson.security.HudsonPrivateSecurityRealm
import hudson.security.FullControlOnceLoggedInAuthorizationStrategy

def env = System.getenv()
def user = env['JENKINS_ADMIN_USER'] ?: 'admin'
def pass = env['JENKINS_ADMIN_PASSWORD']
def j = Jenkins.get()

// The Jenkins CLI refuses to connect until the root URL is set.
def loc = jenkins.model.JenkinsLocationConfiguration.get()
if (!loc.getUrl()) {
    loc.setUrl(env['JENKINS_URL'] ?: 'http://localhost:8080/')
    loc.save()
    println "[init] set Jenkins URL to ${loc.getUrl()}"
}

if (!(j.getSecurityRealm() instanceof HudsonPrivateSecurityRealm)) {
    if (!pass) {
        println '[init] JENKINS_ADMIN_PASSWORD not set - skipping admin creation'
        return
    }
    def realm = new HudsonPrivateSecurityRealm(false)
    realm.createAccount(user, pass)
    j.setSecurityRealm(realm)
    def auth = new FullControlOnceLoggedInAuthorizationStrategy()
    auth.setAllowAnonymousRead(false)
    j.setAuthorizationStrategy(auth)
    j.save()
    println "[init] created Jenkins admin user '${user}'"
}

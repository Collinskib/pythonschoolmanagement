import time
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

opts = Options()
opts.binary_location = "/snap/firefox/current/usr/lib/firefox/firefox"
opts.add_argument("--headless")
opts.profile = "/home/collins/snap/firefox/common/ffdevin-profile"
driver = webdriver.Firefox(options=opts)
try:
    driver.set_window_size(1500, 1150)
    driver.get("http://127.0.0.1:8765/login/")
    wait = WebDriverWait(driver, 20)
    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "input#school_code"))).send_keys("DEMO01")
    driver.find_element(By.CSS_SELECTOR, "input#username").send_keys("admin@demo")
    pw = driver.find_element(By.CSS_SELECTOR, "input#passwordInput")
    pw.send_keys("TestPass123")
    pw.submit()
    wait.until(lambda d: "/login/" not in d.current_url)
    driver.get("http://127.0.0.1:8765/students/id-cards/")
    time.sleep(3)
    # intercept the download anchor
    res = driver.execute_async_script("""
        var done = arguments[0];
        var orig = HTMLAnchorElement.prototype.click;
        HTMLAnchorElement.prototype.click = function() {
            done(this.href.slice(0, 40) + '|len=' + this.href.length + '|name=' + this.download);
        };
        try { downloadCard(); } catch(e) { done('ERR:' + e.message); }
        setTimeout(function(){ done('TIMEOUT-no-canvas'); }, 15000);
    """)
    print("download result:", res)
    # color settings
    driver.execute_script("document.querySelector('[x-data]').__x.$data.showColors = true; document.querySelector('[x-data]').__x.$data.primary = '#dc2626';")
    time.sleep(1)
    t = driver.execute_script("return getComputedStyle(document.getElementById('idCardScene')).getPropertyValue('--idp')")
    print("css var after color change:", t)
finally:
    driver.quit()

import { createRequire } from 'module'
import path from 'path'
import fs from 'fs'
import { fileURLToPath } from 'url'

const require = createRequire(import.meta.url)
const puppeteer = require('../frontend/node_modules/puppeteer-core')

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.resolve(__dirname, '..')

const EDGE_PATH = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'
const OUTPUT_DIR = path.join(ROOT, 'outputs', 'browser_evidence')

fs.mkdirSync(OUTPUT_DIR, { recursive: true })

async function runBrowserTest() {
  console.log('='.repeat(70))
  console.log('       STARTING GENUINE END-TO-END BROWSER DEMONSTRATION')
  console.log('='.repeat(70))
  console.log(`Using Browser Binary: ${EDGE_PATH}`)

  const browser = await puppeteer.launch({
    executablePath: EDGE_PATH,
    headless: 'new',
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage', '--window-size=1440,900'],
  })

  const page = await browser.newPage()
  await page.setViewport({ width: 1440, height: 900 })

  const consoleLogs = []
  page.on('console', (msg) => consoleLogs.push(`[Browser ${msg.type()}] ${msg.text()}`))
  page.on('pageerror', (err) => console.error('[Browser Exception]', err.message))

  try {
    // ------------------------------------------------------------------------
    // Step 1: Open Dashboard
    // ------------------------------------------------------------------------
    console.log('\n[Step 1] Navigating to http://localhost:5173 (Dashboard)...')
    await page.goto('http://localhost:5173', { waitUntil: 'networkidle0', timeout: 15000 })

    // Wait for header and backend connection indicator
    await page.waitForSelector('h1', { timeout: 10000 })
    const titleText = await page.$eval('h1', (el) => el.innerText)
    console.log(`  -> Page Header: "${titleText}"`)

    // Wait for connection indicator
    await page.waitForFunction(
      () => document.body.innerText.includes('Backend connected'),
      { timeout: 10000 }
    )
    console.log('  -> Confirmed: "Backend connected" indicator visible in browser.')

    // Verify hardware telemetry values
    const bodyText = await page.evaluate(() => document.body.innerText)
    const hasCpu = bodyText.includes('Physical / Logical') || bodyText.includes('CPU')
    const hasGpu = bodyText.includes('NVIDIA') || bodyText.includes('GPU') || bodyText.includes('Available')
    const hasBenchmarkMatrix = bodyText.includes('Historical Benchmark Results') && bodyText.includes('Sequential P1T1')

    console.log(`  -> Telemetry verified: CPU Cores (${hasCpu}), GPU (${hasGpu}), Benchmark Matrix (${hasBenchmarkMatrix})`)
    if (!hasCpu || !hasBenchmarkMatrix) throw new Error('Dashboard telemetry or benchmark matrix failed to render!')

    const dashShot = path.join(OUTPUT_DIR, '01_dashboard.png')
    await page.screenshot({ path: dashShot, fullPage: true })
    console.log(`  -> Screenshot saved: ${dashShot}`)

    // ------------------------------------------------------------------------
    // Step 2: Navigate to Deblur Image (Without Reference)
    // ------------------------------------------------------------------------
    console.log('\n[Step 2] Navigating to "Deblur Image" and running job WITHOUT reference image...')
    await page.evaluate(() => {
      const btns = Array.from(document.querySelectorAll('button'))
      const deblurBtn = btns.find((b) => b.innerText.includes('Deblur Image'))
      if (deblurBtn) deblurBtn.click()
    })

    await page.waitForFunction(() => document.body.innerText.includes('Blurry Image (required)'), { timeout: 5000 })

    const blurImgPath = path.join(ROOT, 'data', 'browser_tests', 'test_blur.png')
    const blurInput = await page.$('#blur-input')
    await blurInput.uploadFile(blurImgPath)
    console.log(`  -> Attached blurry input: ${blurImgPath}`)

    // Wait for preview to render
    await page.waitForSelector('img[alt="Blurry preview"]', { timeout: 5000 })
    console.log('  -> Blurry image preview rendered in browser.')

    // Select OpenMP mode
    await page.evaluate(() => {
      const btns = Array.from(document.querySelectorAll('button'))
      const ompBtn = btns.find((b) => b.innerText.trim() === 'OpenMP')
      if (ompBtn) ompBtn.click()
    })

    // Submit Job
    console.log('  -> Submitting job...')
    await page.evaluate(() => {
      const btns = Array.from(document.querySelectorAll('button'))
      const submitBtn = btns.find((b) => b.innerText.includes('Submit Job'))
      if (submitBtn) submitBtn.click()
    })

    // Wait for Job Status card to appear
    await page.waitForFunction(() => document.body.innerText.includes('Job Status'), { timeout: 10000 })
    console.log('  -> Job accepted; status card visible in browser.')

    // Wait for job completion (up to 60s)
    console.log('  -> Waiting for job to transition through stages to completed...')
    await page.waitForFunction(
      () => document.body.innerText.includes('completed') && document.body.innerText.includes('Timing Breakdown'),
      { timeout: 60000 }
    )
    console.log('  -> Job completed successfully!')

    // Verify Quality Metrics says reference not provided
    const noRefText = await page.evaluate(() => document.body.innerText)
    const correctlyNoRef = noRefText.includes('Not available — reference image not provided.')
    console.log(`  -> Confirmed constraint: PSNR/SSIM absent without reference: ${correctlyNoRef}`)
    if (!correctlyNoRef) throw new Error('Expected "Not available — reference image not provided" in quality metrics!')

    // Verify before/after slider rendered
    const hasSlider = await page.evaluate(() => !!document.querySelector('.cursor-col-resize'))
    console.log(`  -> Interactive Before/After slider rendered: ${hasSlider}`)

    const deblurNoRefShot = path.join(OUTPUT_DIR, '02_deblur_without_reference.png')
    await page.screenshot({ path: deblurNoRefShot, fullPage: true })
    console.log(`  -> Screenshot saved: ${deblurNoRefShot}`)

    // ------------------------------------------------------------------------
    // Step 3: Deblur Image WITH Sharp Reference Image
    // ------------------------------------------------------------------------
    console.log('\n[Step 3] Submitting new job WITH sharp reference image (evaluating PSNR/SSIM)...')
    const sharpImgPath = path.join(ROOT, 'data', 'browser_tests', 'test_sharp.png')
    const refInput = await page.$('#ref-input')
    await refInput.uploadFile(sharpImgPath)
    console.log(`  -> Attached sharp reference: ${sharpImgPath}`)

    // Wait for reference filename display
    await page.waitForFunction(() => document.body.innerText.includes('test_sharp.png'), { timeout: 5000 })

    // Submit job with reference
    await page.evaluate(() => {
      const btns = Array.from(document.querySelectorAll('button'))
      const submitBtn = btns.find((b) => b.innerText.includes('Submit Job'))
      if (submitBtn) submitBtn.click()
    })

    console.log('  -> Job with reference submitted. Waiting for completion...')
    await page.waitForFunction(
      () => {
        const text = document.body.innerText
        return text.includes('completed') && text.includes('PSNR') && text.includes('dB') && text.includes('SSIM')
      },
      { timeout: 60000 }
    )
    console.log('  -> Job with reference completed! PSNR and SSIM are now visible.')

    const withRefText = await page.evaluate(() => document.body.innerText)
    const hasPsnrDb = withRefText.includes('dB')
    const hasSsim = withRefText.includes('SSIM')
    console.log(`  -> PSNR dB present: ${hasPsnrDb}, SSIM present: ${hasSsim}`)
    if (!hasPsnrDb || !hasSsim) throw new Error('Expected PSNR dB and SSIM to be present when reference is provided!')

    const deblurWithRefShot = path.join(OUTPUT_DIR, '03_deblur_with_reference.png')
    await page.screenshot({ path: deblurWithRefShot, fullPage: true })
    console.log(`  -> Screenshot saved: ${deblurWithRefShot}`)

    // ------------------------------------------------------------------------
    // Step 4: HPC Analytics Page
    // ------------------------------------------------------------------------
    console.log('\n[Step 4] Navigating to "HPC Analytics" page...')
    await page.evaluate(() => {
      const btns = Array.from(document.querySelectorAll('button'))
      const analyticsBtn = btns.find((b) => b.innerText.includes('HPC Analytics'))
      if (analyticsBtn) analyticsBtn.click()
    })

    await page.waitForFunction(() => document.body.innerText.includes('Historical benchmark results'), { timeout: 10000 })
    await page.waitForSelector('.recharts-responsive-container', { timeout: 10000 })
    console.log('  -> Recharts visualizations rendered successfully.')

    // Switch to "Benchmark Plots" tab
    await page.evaluate(() => {
      const btns = Array.from(document.querySelectorAll('button'))
      const plotsTab = btns.find((b) => b.innerText.includes('Benchmark Plots'))
      if (plotsTab) plotsTab.click()
    })
    await page.waitForFunction(() => document.body.innerText.includes('Execution Time vs Configuration'), { timeout: 5000 })
    console.log('  -> Benchmark Plots tab rendered successfully.')

    // Switch to "Per-Image Metrics" tab
    await page.evaluate(() => {
      const btns = Array.from(document.querySelectorAll('button'))
      const perImgTab = btns.find((b) => b.innerText.includes('Per-Image Metrics'))
      if (perImgTab) perImgTab.click()
    })
    await page.waitForFunction(() => document.body.innerText.includes('synthetic_0100'), { timeout: 5000 })
    console.log('  -> Per-Image Metrics table rendered successfully.')

    const analyticsShot = path.join(OUTPUT_DIR, '04_analytics.png')
    await page.screenshot({ path: analyticsShot, fullPage: true })
    console.log(`  -> Screenshot saved: ${analyticsShot}`)

    // ------------------------------------------------------------------------
    // Step 5: Job History Page
    // ------------------------------------------------------------------------
    console.log('\n[Step 5] Navigating to "Job History" page...')
    await page.evaluate(() => {
      const btns = Array.from(document.querySelectorAll('button'))
      const histBtn = btns.find((b) => b.innerText.includes('Job History'))
      if (histBtn) histBtn.click()
    })

    await page.waitForFunction(() => document.body.innerText.includes('Recent HPC deblurring jobs'), { timeout: 5000 })
    await page.waitForFunction(() => document.body.innerText.includes('job_'), { timeout: 5000 })
    console.log('  -> Job History table populated with submitted jobs.')

    // Expand the first job
    await page.evaluate(() => {
      const jobRow = document.querySelector('button .font-mono')
      if (jobRow) jobRow.closest('button').click()
    })
    await page.waitForFunction(() => document.body.innerText.includes('Execution Logs'), { timeout: 5000 })
    console.log('  -> Job row expanded; execution logs and details verified.')

    const historyShot = path.join(OUTPUT_DIR, '05_history.png')
    await page.screenshot({ path: historyShot, fullPage: true })
    console.log(`  -> Screenshot saved: ${historyShot}`)

    // ------------------------------------------------------------------------
    // Step 6: Edge Case & Validation Testing in Browser
    // ------------------------------------------------------------------------
    console.log('\n[Step 6] Testing edge cases & upload validation in browser...')
    await page.evaluate(() => {
      const btns = Array.from(document.querySelectorAll('button'))
      const deblurBtn = btns.find((b) => b.innerText.includes('Deblur Image'))
      if (deblurBtn) deblurBtn.click()
    })
    await page.waitForFunction(() => document.body.innerText.includes('Blurry Image (required)'), { timeout: 5000 })

    // 6a. Corrupt file upload
    const corruptPath = path.join(ROOT, 'data', 'browser_tests', 'corrupt.png')
    const blurInput2 = await page.$('#blur-input')
    await blurInput2.uploadFile(corruptPath)

    await page.evaluate(() => {
      const btns = Array.from(document.querySelectorAll('button'))
      const submitBtn = btns.find((b) => b.innerText.includes('Submit Job'))
      if (submitBtn) submitBtn.click()
    })

    await page.waitForFunction(() => document.body.innerText.includes('Corrupted or invalid image file'), { timeout: 5000 })
    console.log('  -> Confirmed: Corrupt image upload correctly produces validation error in browser UI.')

    const validationShot = path.join(OUTPUT_DIR, '06_validation_error.png')
    await page.screenshot({ path: validationShot, fullPage: true })
    console.log(`  -> Screenshot saved: ${validationShot}`)

    console.log('\n' + '='.repeat(70))
    console.log('     GENUINE BROWSER END-TO-END DEMONSTRATION SUCCEEDED 100%')
    console.log('='.repeat(70))
  } catch (err) {
    console.error('\n[BROWSER TEST ERROR]', err)
    const errShot = path.join(OUTPUT_DIR, 'error_state.png')
    await page.screenshot({ path: errShot, fullPage: true }).catch(() => {})
    throw err
  } finally {
    await browser.close()
  }
}

runBrowserTest()
  .then(() => process.exit(0))
  .catch((err) => {
    console.error(err)
    process.exit(1)
  })

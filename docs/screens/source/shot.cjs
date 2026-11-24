const { chromium } = require(process.env.PLAYWRIGHT_CORE || "playwright-core");
const [base, outDir, exe] = process.argv.slice(2);
const pages = [['Login', 900], ['Main', 1240], ['Sustentacao', 1240], ['Dominio', 1240], ['Roadmap', 1240], ['Configuracoes', 1240]];
(async () => {
  const b = await chromium.launch({ executablePath: exe, args: ['--disable-gpu'] });
  const p = await b.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  for (const [name, h] of pages) {
    await p.setViewportSize({ width: 1440, height: h });
    await p.goto(`${base}/${name}.dc.html`, { waitUntil: 'networkidle' });
    await p.waitForSelector('body[data-rendered]');
    await p.evaluate(() => document.fonts.ready);
    await p.screenshot({ path: `${outDir}/${name}.png`, fullPage: true });
    console.log(name, 'ok');
  }
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });

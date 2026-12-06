# 微光记账

一个离线、轻量的移动端记账示例，由 **ChxHx** 生成。所有数据只保存在当前手机的浏览器 localStorage 中，不上传网络。

## 功能

- 记录支出/收入：金额、分类、日期、备注。
- 本月结余、收入、支出汇总。
- 按全部/支出/收入筛选明细。
- 分类统计条形图，显示最大支出分类。
- 删除记录、清空数据、复制 JSON 备份。
- 一键载入示例数据。
- 深色模式自动适配，移动端安全区适配。

## 使用

在项目目录运行：

```bash
chxhx serve .
```

然后在浏览器打开提示的地址。也可以把 `index.html` 直接放到任意静态服务器。

## 打包 Android APK

```bash
chxhx apk .
chxhx install .
```

APK 是一个离线 WebView 壳，安装后无需网络即可使用。首次安装需要在 Android 设置中允许 Termux 安装未知应用。

## 数据

- localStorage key：`chxhx.demo.ledger.v1`
- 数据不会同步到云端。
- 清除浏览器/应用数据会丢失记录，请先在“设置”里复制 JSON 备份。

## 文件

- `index.html` 页面结构
- `styles.css` 样式
- `app.js` 逻辑
- `app.json` 应用元数据
- `manifest.webmanifest` PWA 清单
- `sw.js` 离线缓存
- `icon.svg` 图标

## 说明

这是 ChxHx 的内置演示项目，用来验证“生成 → 校验 → 预览 → 打包 APK”的完整流程。你可以用 `chxhx new "你的想法"` 让 DeepSeek Agent 生成自己的应用。

---

由 **1503Dev 开发组** 出品 · ChxHx 1.1.2

<script setup lang="ts">
/**
 * 登录外壳（Phase 348，2026-12-09 用户口径「登录页面重新设计一个现在的太普通了」）。
 *
 * ```text
 * 结构：左侧品牌栏 + 右侧内容区，两张卡拼成一个圆角面板。
 *   左栏放**不随状态变**的东西：系统名、定位、（不）承诺的能力点、项目支持说明；
 *   右栏交给 LoginView 切两种状态（选入口 / 填账号）。
 * 配色：整页浅色 —— 淡蓝紫光晕 + 白面板，不用深色大色块。
 *   深色左栏虽然常见，但本项目是浅色工作台，登录页突然变黑会显得割裂；
 *   浅色渐变同样能做层次，且和登录后的界面连贯。
 * 响应式：≤900px 收起品牌栏，只留右侧面板（避免手机上挤成两栏）。
 * ```
 */
</script>

<template>
  <div class="auth-layout">
    <div class="auth-glow auth-glow-a" aria-hidden="true" />
    <div class="auth-glow auth-glow-b" aria-hidden="true" />

    <div class="auth-shell">
      <aside class="auth-brand">
        <div class="auth-brand-head">
          <div class="auth-logo">档</div>
          <div class="auth-brand-name">
            <strong>教学档案管理系统</strong>
            <span>Teaching Archive Management System</span>
          </div>
        </div>

        <p class="auth-slogan">
          院系 · 教研室 · 教师<br />
          教学档案全流程归档、检查与统计
        </p>

        <ul class="auth-points">
          <li>按学年下发任务，责任到人</li>
          <li>在线填报 / 上传即归档</li>
          <li>检查打分 A · B · C · D 与评级统计</li>
        </ul>

        <div class="auth-brand-foot">
          <span class="auth-foot-line" />
          <span>项目受到 SJGZB2026100 支持</span>
        </div>
      </aside>

      <section class="auth-panel">
        <router-view />
      </section>
    </div>
  </div>
</template>

<style scoped>
.auth-layout {
  position: relative;
  min-height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 48px 32px;
  background: linear-gradient(160deg, #f7f9fc 0%, #eef2f9 52%, #f6f4fb 100%);
  overflow: hidden;
}

/* 两团柔和光晕：不用图片，纯 CSS，换分辨率也不掉质量 */
.auth-glow {
  position: absolute;
  border-radius: 50%;
  filter: blur(72px);
  pointer-events: none;
}

.auth-glow-a {
  width: 520px;
  height: 520px;
  top: -180px;
  left: -140px;
  background: rgba(64, 128, 255, 0.16);
}

.auth-glow-b {
  width: 460px;
  height: 460px;
  right: -160px;
  bottom: -180px;
  background: rgba(139, 108, 240, 0.14);
}

.auth-shell {
  position: relative;
  display: flex;
  width: 100%;
  max-width: 1000px;
  min-height: 552px;
  border-radius: 20px;
  background: #fff;
  box-shadow:
    0 1px 2px rgba(31, 45, 61, 0.04),
    0 24px 64px rgba(31, 45, 61, 0.1);
  overflow: hidden;
}

/* ---- 左：品牌栏 ---- */
.auth-brand {
  position: relative;
  flex: none;
  width: 372px;
  padding: 40px 34px;
  display: flex;
  flex-direction: column;
  gap: 26px;
  background:
    radial-gradient(120% 90% at 0% 0%, rgba(64, 128, 255, 0.14), transparent 60%),
    radial-gradient(110% 90% at 100% 100%, rgba(139, 108, 240, 0.14), transparent 62%),
    linear-gradient(180deg, #f4f7ff 0%, #f7f4fd 100%);
  border-right: 1px solid rgba(31, 45, 61, 0.06);
}

/* 右下角一圈极淡描边：把大块留白撑住，不做成"没画完"的样子 */
.auth-brand::after {
  content: '';
  position: absolute;
  right: -72px;
  bottom: -72px;
  width: 240px;
  height: 240px;
  border-radius: 50%;
  border: 1px solid rgba(99, 118, 240, 0.16);
  box-shadow:
    0 0 0 34px rgba(99, 118, 240, 0.05),
    0 0 0 68px rgba(99, 118, 240, 0.03);
  pointer-events: none;
}

.auth-brand-head {
  display: flex;
  align-items: center;
  gap: 12px;
}

.auth-logo {
  width: 46px;
  height: 46px;
  flex: none;
  border-radius: 13px;
  display: grid;
  place-items: center;
  font-size: 22px;
  font-weight: 700;
  color: #fff;
  background: linear-gradient(135deg, #3b82f6, #7c5cf0);
  box-shadow: 0 8px 18px rgba(88, 106, 240, 0.32);
}

.auth-brand-name {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.auth-brand-name strong {
  font-size: 17px;
  letter-spacing: 0.5px;
  color: #1f2d3d;
}

.auth-brand-name span {
  font-size: 10px;
  line-height: 1.35;
  letter-spacing: 0.2px;
  color: #8a94a6;
}

.auth-slogan {
  margin: 0;
  font-size: 15px;
  line-height: 1.85;
  color: #33415c;
}

.auth-points {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.auth-points li {
  position: relative;
  padding-left: 18px;
  font-size: 13px;
  line-height: 1.6;
  color: #5b6880;
}

.auth-points li::before {
  content: '';
  position: absolute;
  left: 0;
  top: 7px;
  width: 6px;
  height: 6px;
  border-radius: 2px;
  background: linear-gradient(135deg, #3b82f6, #7c5cf0);
}

.auth-brand-foot {
  margin-top: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
  font-size: 11px;
  color: #93a0b5;
}

.auth-foot-line {
  height: 1px;
  background: linear-gradient(90deg, rgba(31, 45, 61, 0.12), transparent);
}

/* ---- 右：内容区 ---- */
.auth-panel {
  flex: 1;
  min-width: 0;
  padding: 40px 44px;
  display: flex;
  flex-direction: column;
  justify-content: center;
}

@media (max-width: 900px) {
  .auth-layout {
    padding: 24px 16px;
  }

  .auth-shell {
    min-height: 0;
    max-width: 460px;
    border-radius: 16px;
  }

  .auth-brand {
    display: none;
  }

  .auth-panel {
    padding: 30px 24px;
  }
}
</style>

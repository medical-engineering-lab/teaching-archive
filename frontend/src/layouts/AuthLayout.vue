<template>
  <div class="auth-layout">
    <div class="auth-panel">
      <router-view />
    </div>
  </div>
</template>

<style scoped>
.auth-layout {
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #f5f7fa;
}

.auth-panel {
  width: 380px;
  padding: 32px;
  background: #fff;
  border-radius: 8px;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.08);
}
</style>

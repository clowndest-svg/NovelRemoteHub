import { shallowRef } from "vue";

export const dialogRequest = shallowRef(null);

export function requestDialog(options) {
  return new Promise((resolve) => {
    dialogRequest.value?.resolve(null);
    dialogRequest.value = { ...options, resolve };
  });
}

export function resolveDialog(value) {
  const request = dialogRequest.value;
  dialogRequest.value = null;
  request?.resolve(value);
}
